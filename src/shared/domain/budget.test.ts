import { describe, expect, it } from 'vitest';
import {
  budgetMatches,
  classifyLeaseTerm,
  classifyUnitScope,
  effectiveMonthlyCost240,
  type Budget,
  type Listing,
} from './budget';
import { DEALS, HOUSING_TYPES, LEASE_TERMS, UNIT_SCOPES } from './housing';

describe('Housing domain constants', () => {
  it('exposes the exact Lean spec variants for HousingType, Deal, LeaseTerm, and UnitScope', () => {
    expect(HOUSING_TYPES).toEqual(['apartment', 'villa', 'officetel', 'house']);
    expect(DEALS).toEqual(['sale', 'jeonse', 'wolse']);
    expect(LEASE_TERMS).toEqual(['standard', 'shortTerm']);
    expect(UNIT_SCOPES).toEqual(['wholeUnit', 'partialUnit']);
  });
});

describe('classifyLeaseTerm', () => {
  it('always classifies sale listings as standard regardless of months, ratio, or keyword', () => {
    expect(classifyLeaseTerm('sale', 100, 100, 3, true)).toBe('standard');
    expect(classifyLeaseTerm('sale', 0, 50, null, true)).toBe('standard');
  });

  it('always classifies jeonse listings as standard regardless of months, ratio, or keyword', () => {
    expect(classifyLeaseTerm('jeonse', 100, 100, 3, true)).toBe('standard');
    expect(classifyLeaseTerm('jeonse', 30000, 0, null, true)).toBe('standard');
  });

  it('classifies wolse with leaseMonths < 11 as shortTerm and >= 11 as standard', () => {
    // Concrete Lean decide examples
    expect(classifyLeaseTerm('wolse', 500, 290, 3, false)).toBe('shortTerm');
    expect(classifyLeaseTerm('wolse', 100, 100, 11, false)).toBe('standard');

    // Boundary & precedence: recorded leaseMonths >= 11 overrides keyword and low deposit ratio
    expect(classifyLeaseTerm('wolse', 100, 100, 10, false)).toBe('shortTerm');
    expect(classifyLeaseTerm('wolse', 100, 100, 11, true)).toBe('standard');
    expect(classifyLeaseTerm('wolse', 100, 100, 24, true)).toBe('standard');
  });

  it('classifies wolse without leaseMonths using keyword or low-deposit ratio fallback', () => {
    // Concrete Lean decide examples
    expect(classifyLeaseTerm('wolse', 250, 250, null, false)).toBe('shortTerm');
    expect(classifyLeaseTerm('wolse', 2000, 150, null, false)).toBe('standard');

    // Low-deposit ratio boundary: deposit <= 3 * monthlyRent with monthlyRent > 0
    expect(classifyLeaseTerm('wolse', 300, 100, null, false)).toBe('shortTerm');
    expect(classifyLeaseTerm('wolse', 301, 100, null, false)).toBe('standard');

    // Zero monthly rent does not trigger ratio fallback
    expect(classifyLeaseTerm('wolse', 0, 0, null, false)).toBe('standard');

    // Keyword triggers shortTerm when leaseMonths is absent
    expect(classifyLeaseTerm('wolse', 5000, 50, null, true)).toBe('shortTerm');
    expect(classifyLeaseTerm('wolse', 5000, 50, undefined, true)).toBe('shortTerm');
  });
});

describe('effectiveMonthlyCost240', () => {
  it('computes exact integer scaled monthly cost (amountManwon + 240 * monthlyRentManwon)', () => {
    expect(effectiveMonthlyCost240(30000, 0)).toBe(30000);
    expect(effectiveMonthlyCost240(1000, 163)).toBe(40120);
    expect(effectiveMonthlyCost240(50000, 150)).toBe(86000);
  });
});

describe('classifyUnitScope', () => {
  it('always classifies sale listings as wholeUnit even with keyword or low peer ratio', () => {
    // Concrete Lean decide example
    expect(classifyUnitScope('sale', 175000, 0, null, true)).toBe('wholeUnit');
    expect(classifyUnitScope('sale', 1000, 0, 100000, true)).toBe('wholeUnit');
  });

  it('classifies rentals with partial-unit keyword as partialUnit', () => {
    expect(classifyUnitScope('jeonse', 80000, 0, null, true)).toBe('partialUnit');
    expect(classifyUnitScope('wolse', 50000, 150, 100000, true)).toBe('partialUnit');
  });

  it('classifies rentals strictly below half peer median as partialUnit and at least half as wholeUnit', () => {
    // Concrete Lean decide examples
    expect(classifyUnitScope('wolse', 1000, 163, 216000, false)).toBe('partialUnit');
    expect(classifyUnitScope('jeonse', 30000, 0, 120000, false)).toBe('partialUnit');
    expect(classifyUnitScope('wolse', 50000, 150, 100000, false)).toBe('wholeUnit');

    // Exact boundary: 2 * effectiveMonthlyCost240 === med -> wholeUnit; -1 -> partialUnit
    expect(classifyUnitScope('jeonse', 50000, 0, 100000, false)).toBe('wholeUnit');
    expect(classifyUnitScope('jeonse', 49999, 0, 100000, false)).toBe('partialUnit');
  });

  it('classifies rentals without peer median and without keyword as wholeUnit', () => {
    expect(classifyUnitScope('jeonse', 1000, 0, null, false)).toBe('wholeUnit');
    expect(classifyUnitScope('wolse', 100, 20, undefined, false)).toBe('wholeUnit');
  });
});

describe('budgetMatches', () => {
  const baseListing: Listing = {
    housingType: 'apartment',
    deal: 'sale',
    amountManwon: 100000,
    monthlyRentManwon: 0,
    floorSpace: 84,
    locationId: 1,
  };

  it('checks maxSale for sale listings and treats null cap as unlimited', () => {
    const uncapped: Budget = { maxSale: null, maxDeposit: 1000, maxMonthlyRent: 50 };
    expect(budgetMatches(uncapped, baseListing)).toBe(true);

    expect(
      budgetMatches({ maxSale: 100000, maxDeposit: null, maxMonthlyRent: null }, baseListing),
    ).toBe(true);
    expect(
      budgetMatches({ maxSale: 99999, maxDeposit: null, maxMonthlyRent: null }, baseListing),
    ).toBe(false);
  });

  it('checks maxDeposit for jeonse listings and treats null cap as unlimited', () => {
    const jeonseListing: Listing = {
      ...baseListing,
      deal: 'jeonse',
      amountManwon: 50000,
      monthlyRentManwon: 0,
    };

    expect(
      budgetMatches({ maxSale: 1000, maxDeposit: null, maxMonthlyRent: 10 }, jeonseListing),
    ).toBe(true);
    expect(
      budgetMatches({ maxSale: null, maxDeposit: 50000, maxMonthlyRent: null }, jeonseListing),
    ).toBe(true);
    expect(
      budgetMatches({ maxSale: null, maxDeposit: 49999, maxMonthlyRent: null }, jeonseListing),
    ).toBe(false);
  });

  it('checks both maxDeposit and maxMonthlyRent for wolse listings', () => {
    const wolseListing: Listing = {
      ...baseListing,
      deal: 'wolse',
      amountManwon: 2000,
      monthlyRentManwon: 120,
    };

    expect(
      budgetMatches({ maxSale: null, maxDeposit: null, maxMonthlyRent: null }, wolseListing),
    ).toBe(true);
    expect(
      budgetMatches({ maxSale: null, maxDeposit: 2000, maxMonthlyRent: 120 }, wolseListing),
    ).toBe(true);
    expect(
      budgetMatches({ maxSale: null, maxDeposit: 1999, maxMonthlyRent: 120 }, wolseListing),
    ).toBe(false);
    expect(
      budgetMatches({ maxSale: null, maxDeposit: 2000, maxMonthlyRent: 119 }, wolseListing),
    ).toBe(false);
    expect(
      budgetMatches({ maxSale: null, maxDeposit: null, maxMonthlyRent: 120 }, wolseListing),
    ).toBe(true);
    expect(
      budgetMatches({ maxSale: null, maxDeposit: 2000, maxMonthlyRent: null }, wolseListing),
    ).toBe(true);
  });
});
