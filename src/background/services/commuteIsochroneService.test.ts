import type { Polygon } from 'geojson';
import { describe, expect, it, vi } from 'vitest';
import type { ApiKeys } from '../../shared/config/apiKeys';
import { createCommuteConstraint } from '../../shared/domain/commute';
import { isPointInIsochrone } from '../../shared/geo/isochrone';
import { NAVER_GEOCODE_URL } from '../clients/naverGeocoder';
import { NOMINATIM_SEARCH_URL } from '../clients/nominatimGeocoder';
import { TRAVELTIME_TIME_MAP_URL } from '../clients/travelTime';
import { computeCommuteOverlay } from './commuteIsochroneService';

const VALID_KEYS: ApiKeys = {
  'X-NCP-APIGW-API-KEY-ID': 'ncp-id',
  'X-NCP-APIGW-API-KEY': 'ncp-secret',
  TRAVELTIME_APP_ID: 'tt-app-id',
  TRAVELTIME_API_KEY: 'tt-api-key',
};

function makeBox(minLng: number, minLat: number, maxLng: number, maxLat: number): Polygon {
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

describe('computeCommuteOverlay', () => {
  it('returns empty overlay state immediately without calling fetch when constraints are empty', async () => {
    const fetchMock = vi.fn<typeof fetch>();

    const overlay = await computeCommuteOverlay([], VALID_KEYS, { fetchFn: fetchMock });

    expect(fetchMock).not.toHaveBeenCalled();
    expect(overlay).toEqual({
      requiredZone: null,
      requiredOverlays: [],
      requiredIntersectionEmpty: false,
      preferredOverlays: [],
      fitBounds: null,
    });
  });

  it('geocodes destinations, fetches TravelTime isochrones, intersects required zones, and preserves preferred overlays', async () => {
    const geocodeResponses: Record<string, { x: string; y: string; roadAddress: string }> = {
      강남역: { x: '127.0276', y: '37.4979', roadAddress: '서울 강남구 강남대로 396' },
      여의도역: { x: '126.9240', y: '37.5216', roadAddress: '서울 영등포구 여의나루로 40' },
      성수역: { x: '127.0560', y: '37.5446', roadAddress: '서울 성동구 아차산로 100' },
    };

    const polygonsByLat: Record<string, Polygon> = {
      '37.4979': makeBox(126.95, 37.45, 127.1, 37.55), // 강남역
      '37.5216': makeBox(126.9, 37.48, 127.05, 37.58), // 여의도역 (overlaps 강남역 at [126.95..127.05, 37.48..37.55])
      '37.5446': makeBox(127.3, 37.7, 127.4, 37.8), // 성수역 (disjoint preferred)
    };

    const fetchMock = vi.fn<typeof fetch>().mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.startsWith(NAVER_GEOCODE_URL)) {
        const query = new URL(url).searchParams.get('query') ?? '';
        const match = geocodeResponses[query];
        return new Response(
          JSON.stringify({ status: 'OK', addresses: match ? [match] : [] }),
          { status: 200 },
        );
      }
      if (url === TRAVELTIME_TIME_MAP_URL) {
        const body = JSON.parse(String(init?.body));
        const latKey = String(body.arrival_searches[0].coords.lat);
        const geometry = polygonsByLat[latKey]!;
        return new Response(
          JSON.stringify({
            type: 'FeatureCollection',
            features: [{ type: 'Feature', properties: {}, geometry }],
          }),
          { status: 200 },
        );
      }
      throw new Error(`Unexpected URL: ${url}`);
    });

    const overlay = await computeCommuteOverlay(
      [
        createCommuteConstraint({
          label: '강남역',
          maxTravelMinutes: 30,
          priority: 'required',
          transportMode: 'publicTransit',
        }),
        createCommuteConstraint({
          label: '여의도역',
          maxTravelMinutes: 40,
          priority: 'required',
          transportMode: 'driving',
        }),
        createCommuteConstraint({
          label: '성수역',
          maxTravelMinutes: 20,
          priority: 'preferred',
          transportMode: 'walking',
        }),
      ],
      VALID_KEYS,
      { fetchFn: fetchMock, now: () => new Date('2026-12-14T21:00:00+09:00') },
    );

    expect(overlay.requiredIntersectionEmpty).toBe(false);
    expect(overlay.requiredZone).not.toBeNull();
    // Point inside intersection of 강남역 & 여의도역
    expect(isPointInIsochrone({ lat: 37.51, lng: 127.0 }, overlay.requiredZone!)).toBe(true);
    // Point only inside 강남역 (outside 여의도역)
    expect(isPointInIsochrone({ lat: 37.46, lng: 127.08 }, overlay.requiredZone!)).toBe(false);
    // Preferred overlay kept intact and never shrunk requiredZone
    expect(overlay.preferredOverlays).toHaveLength(1);
    expect(overlay.preferredOverlays[0]?.constraint.label).toBe('성수역');
  });

  it('surfaces empty required intersection cleanly when required destinations do not overlap', async () => {
    const fetchMock = vi.fn<typeof fetch>().mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.startsWith(NAVER_GEOCODE_URL)) {
        const query = new URL(url).searchParams.get('query') ?? '';
        const coords =
          query === '강남역'
            ? { x: '127.0276', y: '37.4979', roadAddress: '서울' }
            : { x: '129.0403', y: '35.1152', roadAddress: '부산' };
        return new Response(JSON.stringify({ status: 'OK', addresses: [coords] }), {
          status: 200,
        });
      }
      const body = JSON.parse(String(init?.body));
      const lat = body.arrival_searches[0].coords.lat;
      const geometry =
        lat > 36
          ? makeBox(127.0, 37.45, 127.1, 37.55)
          : makeBox(129.0, 35.05, 129.1, 35.15);
      return new Response(
        JSON.stringify({
          type: 'FeatureCollection',
          features: [{ type: 'Feature', properties: {}, geometry }],
        }),
        { status: 200 },
      );
    });

    const overlay = await computeCommuteOverlay(
      [
        createCommuteConstraint({ label: '강남역', maxTravelMinutes: 20, priority: 'required' }),
        createCommuteConstraint({ label: '부산역', maxTravelMinutes: 20, priority: 'required' }),
      ],
      VALID_KEYS,
      { fetchFn: fetchMock },
    );

    expect(overlay.requiredZone).toBeNull();
    expect(overlay.requiredOverlays).toHaveLength(2);
    expect(overlay.requiredIntersectionEmpty).toBe(true);
    expect(overlay.fitBounds).toEqual({
      south: 35.05,
      west: 127.0,
      north: 37.55,
      east: 129.1,
    });
  });

  it('fails fast with a clear error when required API keys are missing', async () => {
    const fetchMock = vi.fn<typeof fetch>();

    await expect(
      computeCommuteOverlay(
        [createCommuteConstraint({ label: '강남역', maxTravelMinutes: 30, priority: 'required' })],
        { 'X-NCP-APIGW-API-KEY-ID': 'only-id' },
        { fetchFn: fetchMock },
      ),
    ).rejects.toThrow(/X-NCP-APIGW-API-KEY/);

    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('falls back to Nominatim POI geocoding when Naver Geocoding returns 0 addresses for a landmark', async () => {
    const fetchMock = vi.fn<typeof fetch>().mockImplementation(async (input) => {
      const url = String(input);
      if (url.startsWith(NAVER_GEOCODE_URL)) {
        return new Response(JSON.stringify({ status: 'OK', addresses: [] }), { status: 200 });
      }
      if (url.startsWith(NOMINATIM_SEARCH_URL)) {
        return new Response(
          JSON.stringify([
            {
              lat: '37.5491107',
              lon: '127.0750012',
              display_name: '세종대학교, 능동로, 군자동, 광진구, 서울특별시',
            },
          ]),
          { status: 200 },
        );
      }
      if (url === TRAVELTIME_TIME_MAP_URL) {
        return new Response(
          JSON.stringify({
            type: 'FeatureCollection',
            features: [{ type: 'Feature', properties: {}, geometry: makeBox(127.0, 37.5, 127.15, 37.6) }],
          }),
          { status: 200 },
        );
      }
      throw new Error(`Unexpected URL: ${url}`);
    });

    const overlay = await computeCommuteOverlay(
      [createCommuteConstraint({ label: '세종대학교', maxTravelMinutes: 30, priority: 'required' })],
      VALID_KEYS,
      { fetchFn: fetchMock },
    );

    expect(overlay.requiredIntersectionEmpty).toBe(false);
    expect(overlay.requiredZone).not.toBeNull();
    expect(isPointInIsochrone({ lat: 37.55, lng: 127.075 }, overlay.requiredZone!)).toBe(true);
  });
});
