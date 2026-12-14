import type { FeatureCollection, MultiPolygon, Polygon } from 'geojson';
import { describe, expect, it, vi } from 'vitest';
import type { TransportMode } from '../../shared/domain/commute';
import {
  TRAVELTIME_TIME_MAP_URL,
  TravelTimeError,
  type TravelTimeCredentials,
  buildTravelTimeRequest,
  computeNextWeekdayMorningKst,
  fetchTravelTimeIsochrone,
  parseTravelTimeGeoJson,
} from './travelTime';

const CREDS: TravelTimeCredentials = {
  appId: 'test-tt-app-id',
  apiKey: 'test-tt-api-key',
};

const SAMPLE_POLYGON: Polygon = {
  type: 'Polygon',
  coordinates: [
    [
      [127.0, 37.45],
      [127.1, 37.45],
      [127.1, 37.55],
      [127.0, 37.55],
      [127.0, 37.45],
    ],
  ],
};

describe('travelTime client', () => {
  describe('computeNextWeekdayMorningKst', () => {
    it('advances Monday KST to Tuesday 09:00 KST', () => {
      // 2026-12-14 is Monday
      const now = new Date('2026-12-14T21:00:00+09:00');
      expect(computeNextWeekdayMorningKst(now)).toBe('2026-12-15T09:00:00+09:00');
    });

    it('advances Friday KST to next Monday 09:00 KST', () => {
      // 2026-12-18 is Friday
      const now = new Date('2026-12-18T10:00:00+09:00');
      expect(computeNextWeekdayMorningKst(now)).toBe('2026-12-21T09:00:00+09:00');
    });

    it('advances Saturday KST to Monday 09:00 KST', () => {
      // 2026-12-19 is Saturday
      const now = new Date('2026-12-19T08:00:00+09:00');
      expect(computeNextWeekdayMorningKst(now)).toBe('2026-12-21T09:00:00+09:00');
    });

    it('advances Sunday KST to Monday 09:00 KST', () => {
      // 2026-12-20 is Sunday
      const now = new Date('2026-12-20T23:30:00+09:00');
      expect(computeNextWeekdayMorningKst(now)).toBe('2026-12-21T09:00:00+09:00');
    });

    it('uses KST calendar day even when UTC date differs', () => {
      // Friday 2026-12-18 20:00 UTC is Saturday 2026-12-19 05:00 KST -> Monday 2026-12-21
      const now = new Date('2026-12-18T20:00:00Z');
      expect(computeNextWeekdayMorningKst(now)).toBe('2026-12-21T09:00:00+09:00');
    });
  });

  describe('buildTravelTimeRequest', () => {
    it.each<[TransportMode, string]>([
      ['publicTransit', 'public_transport'],
      ['driving', 'driving'],
      ['walking', 'walking'],
      ['cycling', 'cycling'],
    ])('maps TransportMode %s to TravelTime transportation.type %s', (mode, expectedType) => {
      const req = buildTravelTimeRequest(
        {
          center: { lat: 37.497942, lng: 127.02761 },
          maxTravelMinutes: 30,
          transportMode: mode,
          arrivalTimeIso: '2026-12-15T09:00:00+09:00',
        },
        CREDS,
      );

      expect(req.url).toBe(TRAVELTIME_TIME_MAP_URL);
      expect(req.headers).toEqual({
        'Content-Type': 'application/json',
        Accept: 'application/geo+json',
        'X-Application-Id': 'test-tt-app-id',
        'X-Api-Key': 'test-tt-api-key',
      });
      expect(req.body).toEqual({
        arrival_searches: [
          {
            id: 'commute_isochrone',
            coords: { lat: 37.497942, lng: 127.02761 },
            transportation: { type: expectedType },
            arrival_time: '2026-12-15T09:00:00+09:00',
            travel_time: 1800,
          },
        ],
        departure_searches: [],
      });
    });

    it('throws TravelTimeError when maxTravelMinutes is not positive', () => {
      expect(() =>
        buildTravelTimeRequest(
          {
            center: { lat: 37.5, lng: 127.0 },
            maxTravelMinutes: 0,
            transportMode: 'publicTransit',
          },
          CREDS,
        ),
      ).toThrow(TravelTimeError);
    });

    it('throws TravelTimeError when credentials are missing', () => {
      expect(() =>
        buildTravelTimeRequest(
          {
            center: { lat: 37.5, lng: 127.0 },
            maxTravelMinutes: 30,
            transportMode: 'publicTransit',
          },
          { appId: '', apiKey: '' },
        ),
      ).toThrow(TravelTimeError);
    });
  });

  describe('parseTravelTimeGeoJson', () => {
    it('extracts Polygon geometry from a GeoJSON FeatureCollection', () => {
      const fc: FeatureCollection = {
        type: 'FeatureCollection',
        features: [
          {
            type: 'Feature',
            properties: { search_id: 'commute_isochrone' },
            geometry: SAMPLE_POLYGON,
          },
        ],
      };

      expect(parseTravelTimeGeoJson(fc)).toEqual(SAMPLE_POLYGON);
    });

    it('extracts MultiPolygon geometry from a GeoJSON FeatureCollection', () => {
      const multi: MultiPolygon = {
        type: 'MultiPolygon',
        coordinates: [SAMPLE_POLYGON.coordinates],
      };
      const fc: FeatureCollection = {
        type: 'FeatureCollection',
        features: [{ type: 'Feature', properties: {}, geometry: multi }],
      };

      expect(parseTravelTimeGeoJson(fc)).toEqual(multi);
    });

    it('throws TravelTimeError when FeatureCollection has no features', () => {
      expect(() =>
        parseTravelTimeGeoJson({ type: 'FeatureCollection', features: [] }),
      ).toThrow(TravelTimeError);
    });
  });

  describe('fetchTravelTimeIsochrone', () => {
    it('POSTs arrival_searches and returns the parsed GeoJSON polygon', async () => {
      const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(
        new Response(
          JSON.stringify({
            type: 'FeatureCollection',
            features: [{ type: 'Feature', properties: {}, geometry: SAMPLE_POLYGON }],
          }),
          { status: 200, headers: { 'Content-Type': 'application/geo+json' } },
        ),
      );

      const geometry = await fetchTravelTimeIsochrone(
        {
          center: { lat: 37.5, lng: 127.05 },
          maxTravelMinutes: 25,
          transportMode: 'cycling',
          arrivalTimeIso: '2026-12-15T09:00:00+09:00',
        },
        CREDS,
        fetchMock,
      );

      expect(geometry).toEqual(SAMPLE_POLYGON);
      expect(fetchMock).toHaveBeenCalledTimes(1);
      const [url, init] = fetchMock.mock.calls[0]!;
      expect(url).toBe(TRAVELTIME_TIME_MAP_URL);
      expect(init?.method).toBe('POST');
      const sentBody = JSON.parse(String(init?.body));
      expect(sentBody.arrival_searches[0].transportation.type).toBe('cycling');
      expect(sentBody.arrival_searches[0].travel_time).toBe(1500);
    });

    it('surfaces HTTP error details in TravelTimeError', async () => {
      const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(
        new Response(JSON.stringify({ description: 'Quota exceeded' }), {
          status: 429,
          statusText: 'Too Many Requests',
        }),
      );

      await expect(
        fetchTravelTimeIsochrone(
          {
            center: { lat: 37.5, lng: 127.05 },
            maxTravelMinutes: 30,
            transportMode: 'publicTransit',
          },
          CREDS,
          fetchMock,
        ),
      ).rejects.toThrow(/429/);
    });
  });
});
