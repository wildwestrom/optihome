import { effectiveMonthlyCost240, type Listing } from '../domain/budget';
import { detectTraps, type Trap } from '../domain/trap';
import {
  isPointInIsochrone,
  type CommuteOverlayState,
  type GeoPoint,
} from '../geo/isochrone';
import type { InterceptedListingRecord } from './listingPayload';

export const MIN_PEER_GROUP_SIZE = 3;
export const FLOOR_AREA_BAND_SQM = 10;

export type ReachabilityStatus = 'reachable' | 'outOfZone' | 'unknown';

export interface EvaluatedListing {
  readonly record: InterceptedListingRecord;
  readonly listing: Listing;
  readonly traps: readonly Trap[];
  readonly reachability: ReachabilityStatus;
  readonly isFlagged: boolean;
}

/**
 * Buckets an exclusive floor area (in square meters) into a 10m² peer band.
 */
export function floorAreaBand(floorSpace: number | null): number | null {
  if (floorSpace === null || !Number.isFinite(floorSpace) || floorSpace <= 0) {
    return null;
  }
  return Math.floor(floorSpace / FLOOR_AREA_BAND_SQM) * FLOOR_AREA_BAND_SQM;
}

function buildPeerGroupKey(record: InterceptedListingRecord): string | null {
  if (!record.complexId || record.listing.deal === 'sale') {
    return null;
  }
  const band = floorAreaBand(record.listing.floorSpace);
  if (band === null) {
    return null;
  }
  return `${record.complexId}|${record.listing.housingType}|${record.listing.deal}|${band}`;
}

function integerMedian(sortedAscending: readonly number[]): number {
  const len = sortedAscending.length;
  const mid = Math.floor(len / 2);
  if (len % 2 === 1) {
    return sortedAscending[mid]!;
  }
  return Math.floor((sortedAscending[mid - 1]! + sortedAscending[mid]!) / 2);
}

/**
 * Computes `peerMedianEffective240` for each peer group that has at least 3
 * live rental listings in the same complex, housing type, deal type, and
 * floor-area band. Groups with fewer than 3 peers or outright sales are omitted
 * (meaning `null` / keyword-only fallback).
 */
function computePeerMedians(
  records: readonly InterceptedListingRecord[],
): Map<string, number> {
  const groups = new Map<string, number[]>();

  for (const record of records) {
    const key = buildPeerGroupKey(record);
    if (!key) {
      continue;
    }
    const cost = effectiveMonthlyCost240(
      record.listing.amountManwon,
      record.listing.monthlyRentManwon,
    );
    const list = groups.get(key);
    if (list) {
      list.push(cost);
    } else {
      groups.set(key, [cost]);
    }
  }

  const medians = new Map<string, number>();
  for (const [key, costs] of groups.entries()) {
    if (costs.length >= MIN_PEER_GROUP_SIZE) {
      costs.sort((a, b) => a - b);
      medians.set(key, integerMedian(costs));
    }
  }
  return medians;
}

/**
 * Evaluates commute reachability for a listing coordinate against the active
 * `CommuteOverlayState` using Turf.js point-in-polygon containment.
 *
 * - Preferred overlays never mark listings as out-of-zone (`Spec.Commute`).
 * - An empty required intersection marks all listings as `outOfZone`.
 * - Missing coordinates when a required zone is active return `unknown`.
 */
export function evaluateReachability(
  coordinates: GeoPoint | null,
  overlay: CommuteOverlayState,
): ReachabilityStatus {
  if (overlay.requiredIntersectionEmpty) {
    return 'outOfZone';
  }
  if (!overlay.requiredZone) {
    return 'reachable';
  }
  if (!coordinates) {
    return 'unknown';
  }
  return isPointInIsochrone(coordinates, overlay.requiredZone)
    ? 'reachable'
    : 'outOfZone';
}

/**
 * Evaluates a single listing record with a precomputed optional peer median.
 */
export function evaluateListingRecord(
  record: InterceptedListingRecord,
  overlay: CommuteOverlayState,
  peerMedianEffective240: number | null = null,
): EvaluatedListing {
  const listing: Listing = {
    ...record.listing,
    peerMedianEffective240:
      record.listing.deal === 'sale' ? null : peerMedianEffective240,
  };

  const traps = detectTraps(
    listing,
    record.floorKind,
    record.maintenanceFeeManwon,
    record.hasShortTermKeyword,
    record.hasPartialUnitKeyword,
  );
  const reachability = evaluateReachability(record.coordinates, overlay);

  return {
    record,
    listing,
    traps,
    reachability,
    isFlagged: traps.length > 0 || reachability === 'outOfZone',
  };
}

/**
 * Evaluates a collection of intercepted listing records, computing opportunistic
 * same-complex `peerMedianEffective240` across peers before running `detectTraps`
 * and Turf.js point-in-polygon reachability tagging.
 */
export function evaluateListings(
  records: readonly InterceptedListingRecord[],
  overlay: CommuteOverlayState,
): Map<string, EvaluatedListing> {
  const peerMedians = computePeerMedians(records);
  const evaluated = new Map<string, EvaluatedListing>();

  for (const record of records) {
    const key = buildPeerGroupKey(record);
    const peerMedian = key ? (peerMedians.get(key) ?? null) : null;
    evaluated.set(
      record.articleId,
      evaluateListingRecord(record, overlay, peerMedian),
    );
  }

  return evaluated;
}
