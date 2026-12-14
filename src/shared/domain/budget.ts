import type { Deal, HousingType, LeaseTerm, UnitScope } from './housing';

/**
 * Exclusive floor area in the configured display unit (currently square meters).
 * Mirrors `Spec.Budget.FloorSpace`.
 */
export type FloorSpace = number;

/**
 * Maximum spending limits for housing search, expressed in manwon (10,000 KRW).
 * Mirrors `Spec.Budget.Budget`.
 */
export interface Budget {
  /** Maximum purchase price in manwon for outright sale listings, if capped. */
  readonly maxSale: number | null;
  /** Maximum deposit in manwon for jeonse and wolse listings, if capped. */
  readonly maxDeposit: number | null;
  /** Maximum monthly rent in manwon for wolse listings, if capped. */
  readonly maxMonthlyRent: number | null;
}

/**
 * A single live residential listing from Naver Land (`fin.land.naver.com`).
 * Mirrors `Spec.Budget.Listing`.
 */
export interface Listing {
  readonly housingType: HousingType;
  readonly deal: Deal;
  readonly amountManwon: number;
  readonly monthlyRentManwon: number;
  readonly floorSpace: FloorSpace | null;
  readonly locationId: number;
  readonly leaseMonths?: number | null;
  readonly peerMedianEffective240?: number | null;
}

/**
 * Classifies a listing as a normal long-term lease or a short-term rental.
 * Mirrors `Spec.Budget.classifyLeaseTerm`.
 */
export function classifyLeaseTerm(
  deal: Deal,
  amountManwon: number,
  monthlyRentManwon: number,
  leaseMonths: number | null | undefined,
  hasShortTermKeyword = false,
): LeaseTerm {
  switch (deal) {
    case 'sale':
    case 'jeonse':
      return 'standard';
    case 'wolse': {
      if (leaseMonths != null) {
        return leaseMonths < 11 ? 'shortTerm' : 'standard';
      }
      if (
        hasShortTermKeyword ||
        (monthlyRentManwon > 0 && amountManwon <= 3 * monthlyRentManwon)
      ) {
        return 'shortTerm';
      }
      return 'standard';
    }
  }
}

/**
 * Computes a scaled monthly rental cost in exact integer arithmetic using a
 * 5% annual deposit-to-rent conversion rate (`amountManwon + 240 * monthlyRentManwon`).
 * Mirrors `Spec.Budget.effectiveMonthlyCost240`.
 */
export function effectiveMonthlyCost240(
  amountManwon: number,
  monthlyRentManwon: number,
): number {
  return amountManwon + 240 * monthlyRentManwon;
}

/**
 * Classifies a listing as a whole-unit dwelling or a partial-unit rental.
 * Mirrors `Spec.Budget.classifyUnitScope`.
 */
export function classifyUnitScope(
  deal: Deal,
  amountManwon: number,
  monthlyRentManwon: number,
  peerMedianEffective240: number | null | undefined,
  hasPartialUnitKeyword = false,
): UnitScope {
  switch (deal) {
    case 'sale':
      return 'wholeUnit';
    case 'jeonse':
    case 'wolse': {
      if (hasPartialUnitKeyword) {
        return 'partialUnit';
      }
      if (peerMedianEffective240 != null) {
        return 2 * effectiveMonthlyCost240(amountManwon, monthlyRentManwon) <
          peerMedianEffective240
          ? 'partialUnit'
          : 'wholeUnit';
      }
      return 'wholeUnit';
    }
  }
}

/**
 * Checks whether a live Naver Land listing is affordable under a budget;
 * omitted (`null`) caps impose no limit for that component.
 * Mirrors `Spec.Budget.Budget.matches`.
 */
export function budgetMatches(budget: Budget, listing: Listing): boolean {
  switch (listing.deal) {
    case 'sale':
      return budget.maxSale == null || listing.amountManwon <= budget.maxSale;
    case 'jeonse':
      return budget.maxDeposit == null || listing.amountManwon <= budget.maxDeposit;
    case 'wolse': {
      const depositOk =
        budget.maxDeposit == null || listing.amountManwon <= budget.maxDeposit;
      const rentOk =
        budget.maxMonthlyRent == null ||
        listing.monthlyRentManwon <= budget.maxMonthlyRent;
      return depositOk && rentOk;
    }
  }
}
