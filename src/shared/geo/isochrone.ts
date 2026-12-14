import bbox from '@turf/bbox';
import booleanPointInPolygon from '@turf/boolean-point-in-polygon';
import { feature, featureCollection, point as turfPoint } from '@turf/helpers';
import intersect from '@turf/intersect';
import type { MultiPolygon, Polygon, Position } from 'geojson';
import type { CommuteConstraint } from '../domain/commute';
import { normalizeCommuteColorIndex } from './commutePalette';

export interface GeoPoint {
  readonly lat: number;
  readonly lng: number;
}

export interface GeoBounds {
  readonly south: number;
  readonly west: number;
  readonly north: number;
  readonly east: number;
}

export type IsochroneGeometry = Polygon | MultiPolygon;

export interface ResolvedIsochrone {
  readonly constraint: CommuteConstraint;
  readonly center: GeoPoint;
  readonly resolvedAddress: string;
  readonly geometry: IsochroneGeometry;
}

export interface CommuteOverlayLayer {
  readonly constraint: CommuteConstraint;
  readonly center: GeoPoint;
  readonly geometry: IsochroneGeometry;
  readonly colorIndex?: number;
}

export type PreferredOverlay = CommuteOverlayLayer;

export interface CommuteOverlayState {
  readonly requiredZone: IsochroneGeometry | null;
  readonly requiredOverlays?: readonly CommuteOverlayLayer[];
  readonly requiredIntersectionEmpty: boolean;
  readonly preferredOverlays: readonly PreferredOverlay[];
  readonly fitBounds: GeoBounds | null;
}

export function emptyCommuteOverlayState(): CommuteOverlayState {
  return {
    requiredZone: null,
    requiredOverlays: [],
    requiredIntersectionEmpty: false,
    preferredOverlays: [],
    fitBounds: null,
  };
}

/**
 * Intersects all required isochrone polygons using Turf.js.
 * Returns `null` when `geometries` is empty or when the intersection is empty.
 */
export function intersectRequiredIsochrones(
  geometries: readonly IsochroneGeometry[],
): IsochroneGeometry | null {
  if (geometries.length === 0) {
    return null;
  }

  let current: IsochroneGeometry = geometries[0]!;
  for (let i = 1; i < geometries.length; i += 1) {
    const next = geometries[i]!;
    const result = intersect(featureCollection([feature(current), feature(next)]));
    if (!result) {
      return null;
    }
    current = result.geometry;
  }
  return current;
}

/**
 * Checks whether a geographic point lies within an isochrone geometry.
 */
export function isPointInIsochrone(
  point: GeoPoint,
  geometry: IsochroneGeometry,
): boolean {
  return booleanPointInPolygon(turfPoint([point.lng, point.lat]), feature(geometry));
}

function computeBounds(geometries: readonly IsochroneGeometry[]): GeoBounds | null {
  if (geometries.length === 0) {
    return null;
  }
  const fc = featureCollection(geometries.map((g) => feature(g)));
  const [minLng, minLat, maxLng, maxLat] = bbox(fc);
  if (
    !Number.isFinite(minLng) ||
    !Number.isFinite(minLat) ||
    !Number.isFinite(maxLng) ||
    !Number.isFinite(maxLat)
  ) {
    return null;
  }
  return {
    south: minLat,
    west: minLng,
    north: maxLat,
    east: maxLng,
  };
}

/**
 * Combines resolved `CommuteConstraint` isochrones into a renderable overlay state:
 * - All `Priority.required` polygons are intersected into `requiredZone`.
 * - If at least one required constraint exists and the intersection is empty,
 *   `requiredIntersectionEmpty` is `true` and `requiredZone` is `null`.
 * - `Priority.preferred` polygons are kept as distinct soft overlays and never
 *   shrink `requiredZone`.
 */
export function buildCommuteOverlayState(
  resolved: readonly ResolvedIsochrone[],
): CommuteOverlayState {
  if (resolved.length === 0) {
    return emptyCommuteOverlayState();
  }

  const indexed = resolved.map((item, idx) => ({
    item,
    colorIndex: normalizeCommuteColorIndex(idx),
  }));

  const required = indexed.filter((entry) => entry.item.constraint.priority === 'required');
  const preferred = indexed.filter((entry) => entry.item.constraint.priority === 'preferred');

  const requiredOverlays: CommuteOverlayLayer[] = required.map(({ item, colorIndex }) => ({
    constraint: item.constraint,
    center: item.center,
    geometry: item.geometry,
    colorIndex,
  }));

  const requiredZone = intersectRequiredIsochrones(requiredOverlays.map((item) => item.geometry));
  const requiredIntersectionEmpty = requiredOverlays.length > 0 && requiredZone === null;

  const preferredOverlays: PreferredOverlay[] = preferred.map(({ item, colorIndex }) => ({
    constraint: item.constraint,
    center: item.center,
    geometry: item.geometry,
    colorIndex,
  }));

  let fitBounds: GeoBounds | null = null;
  if (requiredZone) {
    fitBounds = computeBounds([requiredZone]);
  } else if (requiredOverlays.length > 0) {
    fitBounds = computeBounds(requiredOverlays.map((item) => item.geometry));
  } else if (preferredOverlays.length > 0) {
    fitBounds = computeBounds(preferredOverlays.map((item) => item.geometry));
  }

  return {
    requiredZone,
    requiredOverlays,
    requiredIntersectionEmpty,
    preferredOverlays,
    fitBounds,
  };
}

function positionToGeoPoint(position: Position): GeoPoint {
  const lng = position[0] ?? 0;
  const lat = position[1] ?? 0;
  return { lat, lng };
}

/**
 * Converts a GeoJSON `Polygon` or `MultiPolygon` (which stores `[lng, lat]` pairs)
 * into an array of polygons, each represented as `[outerRing, ...holeRings]` of `{ lat, lng }`.
 */
export function geometryToNaverRings(
  geometry: IsochroneGeometry,
): readonly (readonly (readonly GeoPoint[])[])[] {
  if (geometry.type === 'Polygon') {
    return [geometry.coordinates.map((ring) => ring.map(positionToGeoPoint))];
  }
  return geometry.coordinates.map((polygon) =>
    polygon.map((ring) => ring.map(positionToGeoPoint)),
  );
}
