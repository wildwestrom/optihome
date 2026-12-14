import { describe, expect, it } from 'vitest';
import type { Listing } from './budget';
import {
  FLOOR_KINDS,
  TRAPS,
  detectTraps,
  isHighMaintenanceFee,
  isSubstandardFloor,
} from './trap';

describe('Trap domain constants', () => {
  it('exposes the exact Lean spec variants for FloorKind and Trap', () => {
    expect(FLOOR_KINDS).toEqual(['standard', 'basement', 'rooftop']);
    expect(TRAPS).toEqual([
      'shortTerm',
      'partialUnit',
      'substandardFloor',
      'highMaintenanceFee',
    ]);
  });
});

describe('isSubstandardFloor', () => {
  it('returns false for standard and true for basement or rooftop', () => {
    expect(isSubstandardFloor('standard')).toBe(false);
    expect(isSubstandardFloor('basement')).toBe(true);
    expect(isSubstandardFloor('rooftop')).toBe(true);
  });
});

describe('isHighMaintenanceFee', () => {
  it('returns false for sales regardless of fee (isHighMaintenanceFee_sale_false)', () => {
    expect(isHighMaintenanceFee('sale', 0, 40)).toBe(false);
    expect(isHighMaintenanceFee('sale', 50, 100)).toBe(false);
    expect(isHighMaintenanceFee('sale', 0, null)).toBe(false);
  });

  it('returns false when maintenance fee is absent (isHighMaintenanceFee_none_false)', () => {
    expect(isHighMaintenanceFee('sale', 0, null)).toBe(false);
    expect(isHighMaintenanceFee('jeonse', 0, null)).toBe(false);
    expect(isHighMaintenanceFee('wolse', 50, null)).toBe(false);
    expect(isHighMaintenanceFee('wolse', 50, undefined)).toBe(false);
  });

  it('returns true for rentals with maintenance fee >= 30 manwon (isHighMaintenanceFee_rental_ge30_true)', () => {
    // Concrete Lean decide example
    expect(isHighMaintenanceFee('jeonse', 0, 30)).toBe(true);
    expect(isHighMaintenanceFee('jeonse', 0, 29)).toBe(false);
    expect(isHighMaintenanceFee('wolse', 0, 30)).toBe(true);
    expect(isHighMaintenanceFee('wolse', 200, 30)).toBe(true);
  });

  it('applies the wolse 15-manwon and >30%-of-rent rule with exact integer arithmetic', () => {
    // Concrete Lean decide examples
    expect(isHighMaintenanceFee('wolse', 50, 16)).toBe(true);
    expect(isHighMaintenanceFee('wolse', 50, 15)).toBe(false);
    expect(isHighMaintenanceFee('wolse', 40, 14)).toBe(false);

    // Monthly rent = 0 does not trigger the ratio branch (only >= 30 triggers)
    expect(isHighMaintenanceFee('wolse', 0, 20)).toBe(false);
  });
});

describe('detectTraps', () => {
  it('matches the Lean decide examples', () => {
    const villaWolse: Listing = {
      housingType: 'villa',
      deal: 'wolse',
      amountManwon: 200,
      monthlyRentManwon: 50,
      floorSpace: 30,
      locationId: 1,
    };
    expect(detectTraps(villaWolse, 'basement', 16, false, true)).toEqual([
      'partialUnit',
      'substandardFloor',
      'highMaintenanceFee',
    ]);

    const aptSale: Listing = {
      housingType: 'apartment',
      deal: 'sale',
      amountManwon: 120000,
      monthlyRentManwon: 0,
      floorSpace: 84,
      locationId: 2,
    };
    expect(detectTraps(aptSale, 'standard', 40, true, true)).toEqual([]);
  });

  it('never emits rental-only traps for sales, while still flagging substandard floors (detectTraps_sale_noRentalTraps)', () => {
    const saleListing: Listing = {
      housingType: 'villa',
      deal: 'sale',
      amountManwon: 35000,
      monthlyRentManwon: 0,
      floorSpace: 45,
      locationId: 3,
      leaseMonths: 3,
      peerMedianEffective240: 999999,
    };
    const traps = detectTraps(saleListing, 'rooftop', 50, true, true);
    expect(traps).toEqual(['substandardFloor']);
    expect(traps).not.toContain('shortTerm');
    expect(traps).not.toContain('partialUnit');
    expect(traps).not.toContain('highMaintenanceFee');
  });

  it('emits all four traps in spec order when every condition triggers', () => {
    const trappedWolse: Listing = {
      housingType: 'officetel',
      deal: 'wolse',
      amountManwon: 100,
      monthlyRentManwon: 50,
      floorSpace: 20,
      locationId: 4,
      leaseMonths: 6,
      peerMedianEffective240: 100000,
    };
    expect(detectTraps(trappedWolse, 'basement', 16, false, false)).toEqual([
      'shortTerm',
      'partialUnit',
      'substandardFloor',
      'highMaintenanceFee',
    ]);
  });
});
