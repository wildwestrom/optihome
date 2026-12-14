import { buildProxyHeaders, normalizeProxyBaseUrl } from '../../shared/config/proxy';
import type { GeoPoint } from '../../shared/geo/isochrone';
import { isRecord } from '../../shared/guards';

export const NAVER_GEOCODE_URL = 'https://maps.apigw.ntruss.com/map-geocode/v2/geocode';

export interface NaverGeocoderCredentials {
  readonly clientId: string;
  readonly clientSecret: string;
}

export interface GeocodedAddress {
  readonly query: string;
  readonly center: GeoPoint;
  readonly resolvedAddress: string;
}

export class GeocodingError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'GeocodingError';
  }
}

export class GeocodingNoResultsError extends GeocodingError {
  constructor(query: string) {
    super(`Could not geocode destination "${query.trim()}".`);
    this.name = 'GeocodingNoResultsError';
  }
}

export interface NaverGeocodeHttpRequest {
  readonly url: string;
  readonly headers: Record<string, string>;
}

export function buildNaverGeocodeRequest(
  query: string,
  credentials: NaverGeocoderCredentials,
  proxyBaseUrl?: string,
): NaverGeocodeHttpRequest {
  const cleaned = query.trim();
  if (!cleaned) {
    throw new GeocodingError('Destination label must not be empty.');
  }

  const clientId = credentials.clientId.trim();
  const clientSecret = credentials.clientSecret.trim();
  const proxy = normalizeProxyBaseUrl(proxyBaseUrl);
  const hasCreds = Boolean(clientId && clientSecret);
  if (!hasCreds && !proxy) {
    throw new GeocodingError(
      'Missing Naver Cloud Geocoding credentials (X-NCP-APIGW-API-KEY-ID / X-NCP-APIGW-API-KEY). Configure them in Settings.',
    );
  }

  const params = new URLSearchParams({ query: cleaned });
  const useProxy = !hasCreds && Boolean(proxy);
  return {
    url: useProxy
      ? `${proxy}/api/naver-geocode?${params.toString()}`
      : `${NAVER_GEOCODE_URL}?${params.toString()}`,
    headers: useProxy
      ? buildProxyHeaders({ Accept: 'application/json' })
      : {
          'X-NCP-APIGW-API-KEY-ID': clientId,
          'X-NCP-APIGW-API-KEY': clientSecret,
          Accept: 'application/json',
        },
  };
}

export function parseNaverGeocodeResponse(
  query: string,
  payload: unknown,
): GeocodedAddress {
  if (!isRecord(payload)) {
    throw new GeocodingError('Naver Geocoding returned an invalid JSON payload.');
  }

  const status = payload.status;
  if (typeof status === 'string' && status !== 'OK') {
    const errorMessage =
      typeof payload.errorMessage === 'string' && payload.errorMessage.trim()
        ? payload.errorMessage.trim()
        : status;
    throw new GeocodingError(`Naver Geocoding error: ${errorMessage}`);
  }

  const addresses = payload.addresses;
  if (!Array.isArray(addresses) || addresses.length === 0) {
    throw new GeocodingNoResultsError(query);
  }

  const first = addresses[0];
  if (!isRecord(first)) {
    throw new GeocodingError('Naver Geocoding returned a malformed address entry.');
  }

  const lng = Number(first.x);
  const lat = Number(first.y);
  if (!Number.isFinite(lat) || !Number.isFinite(lng)) {
    throw new GeocodingError('Naver Geocoding response did not include valid coordinates.');
  }

  const roadAddress = typeof first.roadAddress === 'string' ? first.roadAddress.trim() : '';
  const jibunAddress = typeof first.jibunAddress === 'string' ? first.jibunAddress.trim() : '';

  return {
    query: query.trim(),
    center: { lat, lng },
    resolvedAddress: roadAddress || jibunAddress || query.trim(),
  };
}

export async function geocodeNaverAddress(
  query: string,
  credentials: NaverGeocoderCredentials,
  fetchFn: typeof fetch = fetch,
  proxyBaseUrl?: string,
): Promise<GeocodedAddress> {
  const req = buildNaverGeocodeRequest(query, credentials, proxyBaseUrl);

  let response: Response;
  try {
    response = await fetchFn(req.url, {
      method: 'GET',
      headers: req.headers,
    });
  } catch (err) {
    const detail = err instanceof Error ? err.message : String(err);
    throw new GeocodingError(`Naver Geocoding request failed: ${detail}`);
  }

  if (!response.ok) {
    throw new GeocodingError(
      `Naver Geocoding HTTP ${response.status} ${response.statusText}`.trim(),
    );
  }

  let data: unknown;
  try {
    data = await response.json();
  } catch {
    throw new GeocodingError('Naver Geocoding returned invalid JSON.');
  }

  return parseNaverGeocodeResponse(query, data);
}
