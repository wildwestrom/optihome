import { effectiveMonthlyCost240 } from '../domain/budget';
import type { Deal, HousingType } from '../domain/housing';
import type { Trap } from '../domain/trap';
import type { EvaluatedListing, ReachabilityStatus } from '../naverLand/listingEvaluator';

export interface ViewportNumericStats {
  readonly min: number;
  readonly median: number;
  readonly max: number;
}

export interface ViewportListingSample {
  readonly name: string;
  readonly housingType: HousingType;
  readonly deal: Deal;
  readonly amountManwon: number;
  readonly monthlyRentManwon: number;
  readonly floorSpace: number | null;
  readonly floorInfo: string | null;
  readonly maintenanceFeeManwon: number | null;
  readonly reachability: ReachabilityStatus;
  readonly traps: readonly Trap[];
  readonly description: string;
}

export interface ViewportSnapshot {
  readonly totalListings: number;
  readonly flaggedCount: number;
  readonly reachability: {
    readonly reachable: number;
    readonly outOfZone: number;
    readonly unknown: number;
  };
  readonly requiredIntersectionEmpty: boolean;
  readonly trapCounts: {
    readonly shortTerm: number;
    readonly partialUnit: number;
    readonly substandardFloor: number;
    readonly highMaintenanceFee: number;
  };
  readonly cleanStats: {
    readonly amountManwon: ViewportNumericStats | null;
    readonly monthlyRentManwon: ViewportNumericStats | null;
    readonly maintenanceFeeManwon: ViewportNumericStats | null;
  };
  readonly sampleListings: readonly ViewportListingSample[];
}

export interface BuildViewportSnapshotOptions {
  readonly requiredIntersectionEmpty?: boolean;
  readonly maxSamples?: number;
}

const DEFAULT_MAX_SAMPLES = 8;
const MAX_BARE_OUTLIER_RESERVE = 2;
const MAX_DESCRIPTION_CHARS = 140;

function computeNumericStats(values: readonly number[]): ViewportNumericStats | null {
  if (values.length === 0) {
    return null;
  }
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  const median =
    sorted.length % 2 === 1
      ? sorted[mid]!
      : Math.floor((sorted[mid - 1]! + sorted[mid]!) / 2);
  return {
    min: sorted[0]!,
    median,
    max: sorted[sorted.length - 1]!,
  };
}

function truncateDescription(raw: string): string {
  const normalized = raw.replace(/\s+/g, ' ').trim();
  if (normalized.length <= MAX_DESCRIPTION_CHARS) {
    return normalized;
  }
  return `${normalized.slice(0, MAX_DESCRIPTION_CHARS - 1).trimEnd()}…`;
}

function listingSortCost(item: EvaluatedListing): number {
  const { deal, amountManwon, monthlyRentManwon } = item.listing;
  if (deal === 'sale') {
    return amountManwon;
  }
  return effectiveMonthlyCost240(amountManwon, monthlyRentManwon);
}

function toListingSample(item: EvaluatedListing): ViewportListingSample {
  const name =
    item.record.complexName?.trim() ||
    item.record.title?.trim() ||
    `매물 ${item.record.articleId}`;

  return {
    name,
    housingType: item.listing.housingType,
    deal: item.listing.deal,
    amountManwon: item.listing.amountManwon,
    monthlyRentManwon: item.listing.monthlyRentManwon,
    floorSpace: item.listing.floorSpace,
    floorInfo: item.record.floorInfo,
    maintenanceFeeManwon: item.record.maintenanceFeeManwon,
    reachability: item.reachability,
    traps: [...item.traps],
    description: truncateDescription(item.record.rawDescription),
  };
}

/**
 * Builds a compact, JSON-serializable summary of live evaluated listings in the
 * current Naver Land viewport for grounding the retired-agent chat prompt.
 *
 * Unflagged listings are prioritized in ascending price/effective-cost order so
 * unusually cheap listings (potential subtle 미끼매물 not caught by hard-coded
 * traps) surface first alongside their raw descriptions.
 */
export function buildViewportSnapshot(
  evaluations: Iterable<EvaluatedListing>,
  options: BuildViewportSnapshotOptions = {},
): ViewportSnapshot {
  const items = Array.from(evaluations);
  const maxSamples = Math.max(0, options.maxSamples ?? DEFAULT_MAX_SAMPLES);

  let flaggedCount = 0;
  let reachable = 0;
  let outOfZone = 0;
  let unknown = 0;
  let shortTerm = 0;
  let partialUnit = 0;
  let substandardFloor = 0;
  let highMaintenanceFee = 0;

  const cleanAmounts: number[] = [];
  const cleanMonthlyRents: number[] = [];
  const cleanMaintenanceFees: number[] = [];
  const cleanItems: EvaluatedListing[] = [];
  const flaggedItems: EvaluatedListing[] = [];

  for (const item of items) {
    if (item.reachability === 'reachable') {
      reachable += 1;
    } else if (item.reachability === 'outOfZone') {
      outOfZone += 1;
    } else {
      unknown += 1;
    }

    if (item.traps.length > 0) {
      flaggedCount += 1;
      flaggedItems.push(item);
      for (const trap of item.traps) {
        if (trap === 'shortTerm') shortTerm += 1;
        else if (trap === 'partialUnit') partialUnit += 1;
        else if (trap === 'substandardFloor') substandardFloor += 1;
        else if (trap === 'highMaintenanceFee') highMaintenanceFee += 1;
      }
    } else {
      cleanItems.push(item);
      if (item.listing.amountManwon > 0) {
        cleanAmounts.push(item.listing.amountManwon);
      }
      if (item.listing.monthlyRentManwon > 0) {
        cleanMonthlyRents.push(item.listing.monthlyRentManwon);
      }
      if (
        item.record.maintenanceFeeManwon !== null &&
        item.record.maintenanceFeeManwon >= 0
      ) {
        cleanMaintenanceFees.push(item.record.maintenanceFeeManwon);
      }
    }
  }

  // Sort clean items: reachable first, then lowest cost (surfaces suspiciously cheap
  // unflagged listings / potential 미끼매물 first), tie-break by richer description.
  const reachRank = (status: ReachabilityStatus): number =>
    status === 'reachable' ? 0 : status === 'unknown' ? 1 : 2;

  const compareForSample = (a: EvaluatedListing, b: EvaluatedListing): number => {
    const reachDiff = reachRank(a.reachability) - reachRank(b.reachability);
    if (reachDiff !== 0) return reachDiff;
    const costDiff = listingSortCost(a) - listingSortCost(b);
    if (costDiff !== 0) return costDiff;
    return b.record.rawDescription.length - a.record.rawDescription.length;
  };

  cleanItems.sort(compareForSample);
  flaggedItems.sort(compareForSample);

  const cleanWithDescription: EvaluatedListing[] = [];
  const cleanBare: EvaluatedListing[] = [];
  for (const item of cleanItems) {
    if (item.record.rawDescription.trim().length > 0) {
      cleanWithDescription.push(item);
    } else {
      cleanBare.push(item);
    }
  }

  const bareReserve =
    maxSamples > MAX_BARE_OUTLIER_RESERVE
      ? Math.min(MAX_BARE_OUTLIER_RESERVE, cleanBare.length)
      : 0;
  const primaryDescribedBudget = Math.max(0, maxSamples - bareReserve);
  const primaryDescribed = cleanWithDescription.slice(0, primaryDescribedBudget);
  const primaryBare = cleanBare.slice(0, bareReserve);
  const remainingPool = [
    ...cleanWithDescription.slice(primaryDescribed.length),
    ...cleanBare.slice(primaryBare.length),
    ...flaggedItems,
  ];
  const selected = [...primaryDescribed, ...primaryBare, ...remainingPool].slice(
    0,
    maxSamples,
  );

  return {
    totalListings: items.length,
    flaggedCount,
    reachability: { reachable, outOfZone, unknown },
    requiredIntersectionEmpty: Boolean(options.requiredIntersectionEmpty),
    trapCounts: {
      shortTerm,
      partialUnit,
      substandardFloor,
      highMaintenanceFee,
    },
    cleanStats: {
      amountManwon: computeNumericStats(cleanAmounts),
      monthlyRentManwon: computeNumericStats(cleanMonthlyRents),
      maintenanceFeeManwon: computeNumericStats(cleanMaintenanceFees),
    },
    sampleListings: selected.map(toListingSample),
  };
}
