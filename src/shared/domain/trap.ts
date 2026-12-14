import { classifyLeaseTerm, classifyUnitScope, type Listing } from './budget';
import type { Deal } from './housing';

/**
 * Vertical placement category of a residential unit within its building.
 * Mirrors `Spec.Trap.FloorKind`.
 */
export const FLOOR_KINDS = ['standard', 'basement', 'rooftop'] as const;
export type FloorKind = (typeof FLOOR_KINDS)[number];

/**
 * Listing warning flag indicating a common Korean housing trap.
 * Mirrors `Spec.Trap.Trap`.
 */
export const TRAPS = [
  'shortTerm',
  'partialUnit',
  'substandardFloor',
  'highMaintenanceFee',
] as const;
export type Trap = (typeof TRAPS)[number];

/**
 * Checks whether a floor placement is a substandard living space (basement or rooftop).
 * Mirrors `Spec.Trap.isSubstandardFloor`.
 */
export function isSubstandardFloor(floorKind: FloorKind): boolean {
  switch (floorKind) {
    case 'standard':
      return false;
    case 'basement':
    case 'rooftop':
      return true;
  }
}

/**
 * Checks whether a listing carries a disproportionately high monthly maintenance fee.
 * Mirrors `Spec.Trap.isHighMaintenanceFee`.
 */
export function isHighMaintenanceFee(
  deal: Deal,
  monthlyRentManwon: number,
  maintenanceFeeManwon: number | null | undefined,
): boolean {
  if (maintenanceFeeManwon == null) {
    return false;
  }
  switch (deal) {
    case 'sale':
      return false;
    case 'jeonse':
      return maintenanceFeeManwon >= 30;
    case 'wolse':
      return (
        maintenanceFeeManwon >= 30 ||
        (monthlyRentManwon > 0 &&
          maintenanceFeeManwon >= 15 &&
          10 * maintenanceFeeManwon > 3 * monthlyRentManwon)
      );
  }
}

/**
 * Collects all applicable housing trap warnings for a live listing in canonical spec order.
 * Mirrors `Spec.Trap.detectTraps`.
 */
export function detectTraps(
  listing: Listing,
  floorKind: FloorKind,
  maintenanceFeeManwon: number | null | undefined,
  hasShortTermKeyword: boolean,
  hasPartialUnitKeyword: boolean,
): Trap[] {
  const traps: Trap[] = [];

  if (
    classifyLeaseTerm(
      listing.deal,
      listing.amountManwon,
      listing.monthlyRentManwon,
      listing.leaseMonths,
      hasShortTermKeyword,
    ) === 'shortTerm'
  ) {
    traps.push('shortTerm');
  }

  if (
    classifyUnitScope(
      listing.deal,
      listing.amountManwon,
      listing.monthlyRentManwon,
      listing.peerMedianEffective240,
      hasPartialUnitKeyword,
    ) === 'partialUnit'
  ) {
    traps.push('partialUnit');
  }

  if (isSubstandardFloor(floorKind)) {
    traps.push('substandardFloor');
  }

  if (
    isHighMaintenanceFee(
      listing.deal,
      listing.monthlyRentManwon,
      maintenanceFeeManwon,
    )
  ) {
    traps.push('highMaintenanceFee');
  }

  return traps;
}
