import type { MultiPolygon, Polygon } from 'geojson';
import { describe, expect, it } from 'vitest';
import { createCommuteConstraint } from '../domain/commute';
import {
  type ResolvedIsochrone,
  buildCommuteOverlayState,
  geometryToNaverRings,
  intersectRequiredIsochrones,
  isPointInIsochrone,
} from './isochrone';

function makeBoxPolygon(
  minLng: number,
  minLat: number,
  maxLng: number,
  maxLat: number,
): Polygon {
  return {
    type: 'Polygon',
    coordinates: [
      [
        [minLng, minLat],
        [maxLng, minLat],
        [maxLng, maxLat],
        [minLng, maxLat],
        [minLng, minLat],
      ],
    ],
  };
}

describe('isochrone geometry', () => {
  describe('intersectRequiredIsochrones', () => {
    it('returns null when given no polygons', () => {
      expect(intersectRequiredIsochrones([])).toBeNull();
    });

    it('returns the single polygon unchanged when only one required polygon exists', () => {
      const box = makeBoxPolygon(127.0, 37.4, 127.1, 37.5);
      const result = intersectRequiredIsochrones([box]);
      expect(result).toEqual(box);
    });

    it('intersects two overlapping polygons into their shared region', () => {
      const gangnam = makeBoxPolygon(127.0, 37.45, 127.1, 37.55);
      const yeouido = makeBoxPolygon(127.05, 37.48, 127.15, 37.58);

      const intersection = intersectRequiredIsochrones([gangnam, yeouido]);
      expect(intersection).not.toBeNull();
      // Point inside the overlap [127.05..127.1, 37.48..37.55]
      expect(isPointInIsochrone({ lat: 37.51, lng: 127.07 }, intersection!)).toBe(true);
      // Point only in gangnam
      expect(isPointInIsochrone({ lat: 37.46, lng: 127.01 }, intersection!)).toBe(false);
      // Point only in yeouido
      expect(isPointInIsochrone({ lat: 37.57, lng: 127.14 }, intersection!)).toBe(false);
    });

    it('intersects three overlapping polygons iteratively', () => {
      const a = makeBoxPolygon(127.0, 37.4, 127.2, 37.6);
      const b = makeBoxPolygon(127.05, 37.45, 127.25, 37.65);
      const c = makeBoxPolygon(127.1, 37.5, 127.15, 37.55);

      const intersection = intersectRequiredIsochrones([a, b, c]);
      expect(intersection).not.toBeNull();
      expect(isPointInIsochrone({ lat: 37.52, lng: 127.12 }, intersection!)).toBe(true);
      expect(isPointInIsochrone({ lat: 37.47, lng: 127.07 }, intersection!)).toBe(false);
    });

    it('returns null when required polygons are disjoint', () => {
      const seoul = makeBoxPolygon(126.9, 37.5, 127.0, 37.6);
      const busan = makeBoxPolygon(129.0, 35.1, 129.1, 35.2);

      expect(intersectRequiredIsochrones([seoul, busan])).toBeNull();
    });

    it('handles MultiPolygon inputs during intersection', () => {
      const multi: MultiPolygon = {
        type: 'MultiPolygon',
        coordinates: [
          makeBoxPolygon(126.9, 37.5, 127.0, 37.6).coordinates,
          makeBoxPolygon(127.1, 37.5, 127.2, 37.6).coordinates,
        ],
      };
      const overlapSecond = makeBoxPolygon(127.15, 37.52, 127.25, 37.58);

      const intersection = intersectRequiredIsochrones([multi, overlapSecond]);
      expect(intersection).not.toBeNull();
      expect(isPointInIsochrone({ lat: 37.55, lng: 127.17 }, intersection!)).toBe(true);
      expect(isPointInIsochrone({ lat: 37.55, lng: 126.95 }, intersection!)).toBe(false);
    });
  });

  describe('buildCommuteOverlayState', () => {
    it('keeps preferred overlays separate and never shrinks the required zone', () => {
      const requiredA: ResolvedIsochrone = {
        constraint: createCommuteConstraint({
          label: '강남역',
          maxTravelMinutes: 30,
          priority: 'required',
        }),
        center: { lat: 37.5, lng: 127.05 },
        resolvedAddress: '서울 강남구',
        geometry: makeBoxPolygon(127.0, 37.45, 127.1, 37.55),
      };
      const disjointPreferred: ResolvedIsochrone = {
        constraint: createCommuteConstraint({
          label: '성수역',
          maxTravelMinutes: 20,
          priority: 'preferred',
          transportMode: 'walking',
        }),
        center: { lat: 37.7, lng: 127.5 },
        resolvedAddress: '서울 성동구',
        geometry: makeBoxPolygon(127.45, 37.65, 127.55, 37.75),
      };

      const state = buildCommuteOverlayState([requiredA, disjointPreferred]);

      expect(state.requiredIntersectionEmpty).toBe(false);
      expect(state.requiredZone).toEqual(requiredA.geometry);
      expect(state.preferredOverlays).toHaveLength(1);
      expect(state.preferredOverlays[0]?.constraint.label).toBe('성수역');
      expect(state.preferredOverlays[0]?.constraint.transportMode).toBe('walking');
      expect(state.fitBounds).toEqual({
        south: 37.45,
        west: 127.0,
        north: 37.55,
        east: 127.1,
      });
    });

    it('surfaces empty required intersection cleanly without crashing', () => {
      const seoul: ResolvedIsochrone = {
        constraint: createCommuteConstraint({
          label: '강남역',
          maxTravelMinutes: 15,
          priority: 'required',
        }),
        center: { lat: 37.5, lng: 127.0 },
        resolvedAddress: '서울',
        geometry: makeBoxPolygon(126.95, 37.48, 127.05, 37.52),
      };
      const busan: ResolvedIsochrone = {
        constraint: createCommuteConstraint({
          label: '부산역',
          maxTravelMinutes: 15,
          priority: 'required',
        }),
        center: { lat: 35.11, lng: 129.04 },
        resolvedAddress: '부산',
        geometry: makeBoxPolygon(129.0, 35.1, 129.1, 35.15),
      };

      const state = buildCommuteOverlayState([seoul, busan]);

      expect(state.requiredZone).toBeNull();
      expect(state.requiredOverlays).toHaveLength(2);
      expect(state.requiredOverlays?.[0]?.colorIndex).toBe(0);
      expect(state.requiredOverlays?.[1]?.colorIndex).toBe(1);
      expect(state.requiredIntersectionEmpty).toBe(true);
      expect(state.preferredOverlays).toEqual([]);
      expect(state.fitBounds).toEqual({
        south: 35.1,
        west: 126.95,
        north: 37.52,
        east: 129.1,
      });
    });

    it('preserves each required overlay with distinct color indices and computes intersection + fitBounds for 2+ overlapping required constraints', () => {
      const gangnam: ResolvedIsochrone = {
        constraint: createCommuteConstraint({
          label: '강남역',
          maxTravelMinutes: 35,
          priority: 'required',
        }),
        center: { lat: 37.4979, lng: 127.0276 },
        resolvedAddress: '서울 강남구',
        geometry: makeBoxPolygon(126.95, 37.45, 127.1, 37.55),
      };
      const yeouido: ResolvedIsochrone = {
        constraint: createCommuteConstraint({
          label: '여의도역',
          maxTravelMinutes: 45,
          priority: 'required',
        }),
        center: { lat: 37.5216, lng: 126.924 },
        resolvedAddress: '서울 영등포구',
        geometry: makeBoxPolygon(126.85, 37.48, 127.02, 37.58),
      };

      const state = buildCommuteOverlayState([gangnam, yeouido]);

      expect(state.requiredIntersectionEmpty).toBe(false);
      expect(state.requiredZone).not.toBeNull();
      expect(state.requiredOverlays).toHaveLength(2);
      expect(state.requiredOverlays?.[0]?.colorIndex).toBe(0);
      expect(state.requiredOverlays?.[1]?.colorIndex).toBe(1);
      // Point inside intersection is in requiredZone
      expect(isPointInIsochrone({ lat: 37.5, lng: 126.98 }, state.requiredZone!)).toBe(true);
      // Point only inside 강남역 is in requiredOverlays[0] but not intersection
      expect(isPointInIsochrone({ lat: 37.46, lng: 127.08 }, state.requiredZone!)).toBe(false);
      expect(
        isPointInIsochrone({ lat: 37.46, lng: 127.08 }, state.requiredOverlays![0]!.geometry),
      ).toBe(true);
      // fitBounds focuses tightly on the actionable intersection when it exists
      expect(state.fitBounds).toEqual({
        south: 37.48,
        west: 126.95,
        north: 37.55,
        east: 127.02,
      });
    });

    it('computes fitBounds from preferred overlays when there are no required constraints', () => {
      const preferred: ResolvedIsochrone = {
        constraint: createCommuteConstraint({
          label: '홍대입구역',
          maxTravelMinutes: 25,
          priority: 'preferred',
        }),
        center: { lat: 37.557, lng: 126.924 },
        resolvedAddress: '서울 마포구',
        geometry: makeBoxPolygon(126.9, 37.54, 126.95, 37.58),
      };

      const state = buildCommuteOverlayState([preferred]);

      expect(state.requiredZone).toBeNull();
      expect(state.requiredIntersectionEmpty).toBe(false);
      expect(state.preferredOverlays).toHaveLength(1);
      expect(state.fitBounds).toEqual({
        south: 37.54,
        west: 126.9,
        north: 37.58,
        east: 126.95,
      });
    });

    it('returns an empty overlay state when given no constraints', () => {
      const state = buildCommuteOverlayState([]);
      expect(state).toEqual({
        requiredZone: null,
        requiredOverlays: [],
        requiredIntersectionEmpty: false,
        preferredOverlays: [],
        fitBounds: null,
      });
    });
  });

  describe('geometryToNaverRings', () => {
    it('converts GeoJSON [lng, lat] Polygon rings into { lat, lng } coordinate rings', () => {
      const polygon: Polygon = {
        type: 'Polygon',
        coordinates: [
          [
            [127.0, 37.5],
            [127.1, 37.5],
            [127.1, 37.6],
            [127.0, 37.5],
          ],
        ],
      };

      const polygons = geometryToNaverRings(polygon);
      expect(polygons).toEqual([
        [
          [
            { lat: 37.5, lng: 127.0 },
            { lat: 37.5, lng: 127.1 },
            { lat: 37.6, lng: 127.1 },
            { lat: 37.5, lng: 127.0 },
          ],
        ],
      ]);
    });

    it('splits MultiPolygon into separate polygon ring arrays preserving holes', () => {
      const multi: MultiPolygon = {
        type: 'MultiPolygon',
        coordinates: [
          [
            [
              [127.0, 37.5],
              [127.2, 37.5],
              [127.2, 37.7],
              [127.0, 37.5],
            ],
            [
              [127.05, 37.55],
              [127.1, 37.55],
              [127.1, 37.6],
              [127.05, 37.55],
            ],
          ],
          [
            [
              [128.0, 36.0],
              [128.1, 36.0],
              [128.1, 36.1],
              [128.0, 36.0],
            ],
          ],
        ],
      };

      const polygons = geometryToNaverRings(multi);
      expect(polygons).toHaveLength(2);
      expect(polygons[0]).toHaveLength(2); // outer + hole
      expect(polygons[1]).toHaveLength(1);
    });
  });
});
