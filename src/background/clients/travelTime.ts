import type { MultiPolygon, Polygon } from 'geojson';
import { buildProxyHeaders, normalizeProxyBaseUrl } from '../../shared/config/proxy';
import {
  DEFAULT_TRANSPORT_MODE,
  type TransportMode,
} from '../../shared/domain/commute';
import type { GeoPoint, IsochroneGeometry } from '../../shared/geo/isochrone';
import { isRecord } from '../../shared/guards';

export const TRAVELTIME_TIME_MAP_URL = 'https://api.traveltimeapp.com/v4/time-map';

const KST_OFFSET_MS = 9 * 60 * 60 * 1000;

export const TRANSPORT_MODE_TO_TRAVELTIME: Readonly<Record<TransportMode, string>> = {
  publicTransit: 'public_transport',
  driving: 'driving',
  walking: 'walking',
  cycling: 'cycling',
};

export interface TravelTimeCredentials {
  readonly appId: string;
  readonly apiKey: string;
}

export interface TravelTimeIsochroneParams {
  readonly center: GeoPoint;
  readonly maxTravelMinutes: number;
  readonly transportMode?: TransportMode;
  readonly arrivalTimeIso?: string;
}

export interface TravelTimeArrivalSearch {
  readonly id: string;
  readonly coords: { readonly lat: number; readonly lng: number };
  readonly transportation: { readonly type: string };
  readonly arrival_time: string;
  readonly travel_time: number;
}

export interface TravelTimeRequestBody {
  readonly arrival_searches: readonly TravelTimeArrivalSearch[];
  readonly departure_searches: readonly [];
}

export interface TravelTimeHttpRequest {
  readonly url: string;
  readonly headers: Record<string, string>;
  readonly body: TravelTimeRequestBody;
}

export class TravelTimeError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'TravelTimeError';
  }
}

function pad2(n: number): string {
  return String(n).padStart(2, '0');
}

/**
 * Computes the next weekday (Mon-Fri) at 09:00:00 KST (`+09:00`),
 * independent of the host system's local timezone.
 */
export function computeNextWeekdayMorningKst(now: Date = new Date()): string {
  const kstNow = new Date(now.getTime() + KST_OFFSET_MS);
  const candidate = new Date(
    Date.UTC(kstNow.getUTCFullYear(), kstNow.getUTCMonth(), kstNow.getUTCDate() + 1),
  );

  // Advance past Saturday (6) and Sunday (0)
  while (candidate.getUTCDay() === 0 || candidate.getUTCDay() === 6) {
    candidate.setUTCDate(candidate.getUTCDate() + 1);
  }

  const year = candidate.getUTCFullYear();
  const month = pad2(candidate.getUTCMonth() + 1);
  const day = pad2(candidate.getUTCDate());
  return `${year}-${month}-${day}T09:00:00+09:00`;
}

export function buildTravelTimeRequest(
  params: TravelTimeIsochroneParams,
  credentials: TravelTimeCredentials,
  now: Date = new Date(),
  proxyBaseUrl?: string,
): TravelTimeHttpRequest {
  if (!Number.isFinite(params.maxTravelMinutes) || params.maxTravelMinutes <= 0) {
    throw new TravelTimeError('maxTravelMinutes must be a positive number.');
  }

  const appId = credentials.appId.trim();
  const apiKey = credentials.apiKey.trim();
  const proxy = normalizeProxyBaseUrl(proxyBaseUrl);
  const hasCreds = Boolean(appId && apiKey);
  if (!hasCreds && !proxy) {
    throw new TravelTimeError(
      'Missing TravelTime credentials (TRAVELTIME_APP_ID / TRAVELTIME_API_KEY). Configure them in Settings.',
    );
  }

  const mode = params.transportMode ?? DEFAULT_TRANSPORT_MODE;
  const arrivalTime = params.arrivalTimeIso ?? computeNextWeekdayMorningKst(now);
  const useProxy = !hasCreds && Boolean(proxy);

  return {
    url: useProxy ? `${proxy}/api/traveltime` : TRAVELTIME_TIME_MAP_URL,
    headers: useProxy
      ? buildProxyHeaders({
          'Content-Type': 'application/json',
          Accept: 'application/geo+json',
        })
      : {
          'Content-Type': 'application/json',
          Accept: 'application/geo+json',
          'X-Application-Id': appId,
          'X-Api-Key': apiKey,
        },
    body: {
      arrival_searches: [
        {
          id: 'commute_isochrone',
          coords: { lat: params.center.lat, lng: params.center.lng },
          transportation: { type: TRANSPORT_MODE_TO_TRAVELTIME[mode] },
          arrival_time: arrivalTime,
          travel_time: Math.round(params.maxTravelMinutes * 60),
        },
      ],
      departure_searches: [],
    },
  };
}

function isIsochroneGeometry(value: unknown): value is Polygon | MultiPolygon {
  if (!isRecord(value)) {
    return false;
  }
  return (
    (value.type === 'Polygon' || value.type === 'MultiPolygon') &&
    Array.isArray(value.coordinates)
  );
}

export function parseTravelTimeGeoJson(payload: unknown): IsochroneGeometry {
  if (!isRecord(payload) || payload.type !== 'FeatureCollection') {
    throw new TravelTimeError('TravelTime API did not return a GeoJSON FeatureCollection.');
  }
  const features = payload.features;
  if (!Array.isArray(features) || features.length === 0) {
    throw new TravelTimeError('TravelTime API returned no isochrone features.');
  }
  const first = features[0];
  if (!isRecord(first) || !isIsochroneGeometry(first.geometry)) {
    throw new TravelTimeError(
      'TravelTime API returned an invalid or non-polygonal GeoJSON geometry.',
    );
  }
  return first.geometry;
}

export async function fetchTravelTimeIsochrone(
  params: TravelTimeIsochroneParams,
  credentials: TravelTimeCredentials,
  fetchFn: typeof fetch = fetch,
  now: Date = new Date(),
  proxyBaseUrl?: string,
): Promise<IsochroneGeometry> {
  const req = buildTravelTimeRequest(params, credentials, now, proxyBaseUrl);

  let response: Response;
  try {
    response = await fetchFn(req.url, {
      method: 'POST',
      headers: req.headers,
      body: JSON.stringify(req.body),
    });
  } catch (err) {
    const detail = err instanceof Error ? err.message : String(err);
    throw new TravelTimeError(`TravelTime API request failed: ${detail}`);
  }

  if (!response.ok) {
    let detail = '';
    try {
      const errBody = await response.json();
      if (isRecord(errBody) && typeof errBody.description === 'string') {
        detail = `: ${errBody.description}`;
      }
    } catch {
      // Ignore non-JSON error body
    }
    throw new TravelTimeError(
      `TravelTime API HTTP ${response.status} ${response.statusText}${detail}`.trim(),
    );
  }

  let data: unknown;
  try {
    data = await response.json();
  } catch {
    throw new TravelTimeError('TravelTime API returned invalid JSON.');
  }

  return parseTravelTimeGeoJson(data);
}
