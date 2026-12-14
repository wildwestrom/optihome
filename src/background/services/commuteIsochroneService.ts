import type { ApiKeys } from '../../shared/config/apiKeys';
import type { CommuteConstraint } from '../../shared/domain/commute';
import {
  type CommuteOverlayState,
  type ResolvedIsochrone,
  buildCommuteOverlayState,
  emptyCommuteOverlayState,
} from '../../shared/geo/isochrone';
import {
  type GeocodedAddress,
  GeocodingNoResultsError,
  type NaverGeocoderCredentials,
  geocodeNaverAddress,
} from '../clients/naverGeocoder';
import { geocodeNominatimPoi } from '../clients/nominatimGeocoder';
import {
  type TravelTimeCredentials,
  computeNextWeekdayMorningKst,
  fetchTravelTimeIsochrone,
} from '../clients/travelTime';

export interface ComputeCommuteOverlayOptions {
  readonly fetchFn?: typeof fetch;
  readonly now?: () => Date;
}

function resolveRequiredCredentials(keys: ApiKeys): {
  readonly naver: NaverGeocoderCredentials;
  readonly travelTime: TravelTimeCredentials;
} {
  const clientId = keys['X-NCP-APIGW-API-KEY-ID']?.trim() ?? '';
  const clientSecret = keys['X-NCP-APIGW-API-KEY']?.trim() ?? '';
  const appId = keys.TRAVELTIME_APP_ID?.trim() ?? '';
  const apiKey = keys.TRAVELTIME_API_KEY?.trim() ?? '';

  const missing: string[] = [];
  if (!clientId) missing.push('X-NCP-APIGW-API-KEY-ID');
  if (!clientSecret) missing.push('X-NCP-APIGW-API-KEY');
  if (!appId) missing.push('TRAVELTIME_APP_ID');
  if (!apiKey) missing.push('TRAVELTIME_API_KEY');

  if (missing.length > 0) {
    throw new Error(
      `Missing required API key(s) for commute isochrones: ${missing.join(', ')}. Configure them in Settings.`,
    );
  }

  return {
    naver: { clientId, clientSecret },
    travelTime: { appId, apiKey },
  };
}

async function geocodeDestination(
  label: string,
  naver: NaverGeocoderCredentials,
  fetchFn: typeof fetch,
): Promise<GeocodedAddress> {
  try {
    return await geocodeNaverAddress(label, naver, fetchFn);
  } catch (err) {
    if (err instanceof GeocodingNoResultsError) {
      return geocodeNominatimPoi(label, fetchFn);
    }
    throw err;
  }
}

/**
 * Resolves a list of `CommuteConstraint`s end-to-end:
 * 1. Geocodes each destination label via Naver Cloud Maps Geocoding (for addresses),
 *    falling back to OpenStreetMap Nominatim for Korean POIs/landmarks/stations.
 * 2. Fetches GeoJSON isochrones from TravelTime for next weekday 09:00 KST arrival.
 * 3. Intersects all `Priority.required` polygons with Turf.js while keeping
 *    `Priority.preferred` polygons as distinct soft overlays.
 */
export async function computeCommuteOverlay(
  constraints: readonly CommuteConstraint[],
  apiKeys: ApiKeys,
  options: ComputeCommuteOverlayOptions = {},
): Promise<CommuteOverlayState> {
  if (constraints.length === 0) {
    return emptyCommuteOverlayState();
  }

  const { naver, travelTime } = resolveRequiredCredentials(apiKeys);
  const fetchFn = options.fetchFn ?? fetch;
  const currentNow = (options.now ?? (() => new Date()))();
  const arrivalTimeIso = computeNextWeekdayMorningKst(currentNow);

  const resolved: ResolvedIsochrone[] = await Promise.all(
    constraints.map(async (constraint) => {
      const geocoded = await geocodeDestination(constraint.label, naver, fetchFn);
      const geometry = await fetchTravelTimeIsochrone(
        {
          center: geocoded.center,
          maxTravelMinutes: constraint.maxTravelMinutes,
          transportMode: constraint.transportMode,
          arrivalTimeIso,
        },
        travelTime,
        fetchFn,
        currentNow,
      );

      return {
        constraint,
        center: geocoded.center,
        resolvedAddress: geocoded.resolvedAddress,
        geometry,
      };
    }),
  );

  return buildCommuteOverlayState(resolved);
}
