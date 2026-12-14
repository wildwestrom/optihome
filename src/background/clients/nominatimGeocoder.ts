import { isRecord } from '../../shared/guards';
import { type GeocodedAddress, GeocodingError } from './naverGeocoder';

export const NOMINATIM_SEARCH_URL = 'https://nominatim.openstreetmap.org/search';

export function buildNominatimSearchUrl(query: string): string {
  const cleaned = query.trim();
  if (!cleaned) {
    throw new GeocodingError('Destination label must not be empty.');
  }
  const params = new URLSearchParams({
    q: cleaned,
    countrycodes: 'kr',
    format: 'json',
    limit: '1',
  });
  return `${NOMINATIM_SEARCH_URL}?${params.toString()}`;
}

export function parseNominatimResponse(query: string, payload: unknown): GeocodedAddress {
  if (!Array.isArray(payload)) {
    throw new GeocodingError('Nominatim returned an invalid JSON payload.');
  }
  if (payload.length === 0) {
    throw new GeocodingError(`Could not geocode destination "${query.trim()}".`);
  }

  const first = payload[0];
  if (!isRecord(first)) {
    throw new GeocodingError('Nominatim returned a malformed place entry.');
  }

  const lat = Number(first.lat);
  const lng = Number(first.lon);
  if (!Number.isFinite(lat) || !Number.isFinite(lng)) {
    throw new GeocodingError('Nominatim response did not include valid coordinates.');
  }

  const displayName = typeof first.display_name === 'string' ? first.display_name.trim() : '';
  return {
    query: query.trim(),
    center: { lat, lng },
    resolvedAddress: displayName || query.trim(),
  };
}

export async function geocodeNominatimPoi(
  query: string,
  fetchFn: typeof fetch = fetch,
): Promise<GeocodedAddress> {
  const url = buildNominatimSearchUrl(query);

  let response: Response;
  try {
    response = await fetchFn(url, {
      method: 'GET',
      headers: {
        Accept: 'application/json',
        'Accept-Language': 'ko,en',
      },
    });
  } catch (err) {
    const detail = err instanceof Error ? err.message : String(err);
    throw new GeocodingError(`POI geocoding request failed: ${detail}`);
  }

  if (!response.ok) {
    throw new GeocodingError(
      `POI geocoding HTTP ${response.status} ${response.statusText}`.trim(),
    );
  }

  let data: unknown;
  try {
    data = await response.json();
  } catch {
    throw new GeocodingError('POI geocoding returned invalid JSON.');
  }

  return parseNominatimResponse(query, data);
}
