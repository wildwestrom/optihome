import { describe, expect, it } from 'vitest';
import { createCommuteConstraint } from './commute';
import { applyCriteriaPatch, createEmptySearchCriteria, type SearchCriteria } from './criteria';
import { buildCriteriaChips, formatManwon } from './criteriaChips';

describe('formatManwon', () => {
  it('formats manwon values into readable Korean eok/man notation', () => {
    expect(formatManwon(100)).toBe('100만');
    expect(formatManwon(1500)).toBe('1,500만');
    expect(formatManwon(50000)).toBe('5억');
    expect(formatManwon(35000)).toBe('3억 5,000만');
  });
});

describe('buildCriteriaChips', () => {
  it('returns an empty list for empty SearchCriteria', () => {
    expect(buildCriteriaChips(createEmptySearchCriteria())).toEqual([]);
  });

  it('builds removable chips for housingTypes, deals, budget, floorSpace, and commutes', () => {
    const criteria: SearchCriteria = {
      housingTypes: ['apartment', 'officetel'],
      deals: ['jeonse', 'wolse'],
      budget: {
        maxSale: 80000,
        maxDeposit: 35000,
        maxMonthlyRent: 100,
      },
      minFloorSpace: 33,
      maxFloorSpace: 84,
      commutes: [
        createCommuteConstraint({
          label: '강남역',
          maxTravelMinutes: 30,
          priority: 'required',
          transportMode: 'publicTransit',
        }),
        createCommuteConstraint({
          label: '판교역',
          maxTravelMinutes: 40,
          priority: 'preferred',
          transportMode: 'driving',
        }),
      ],
      hideTraps: true,
    };

    const chips = buildCriteriaChips(criteria);
    expect(chips.map((c) => c.label)).toEqual([
      'Apartment',
      'Officetel',
      'Jeonse',
      'Wolse',
      'Sale ≤ 8억',
      'Deposit ≤ 3억 5,000만',
      'Rent ≤ 100만',
      'Area ≥ 33㎡',
      'Area ≤ 84㎡',
      '강남역 ≤30m (Required)',
      '판교역 ≤40m · Driving (Preferred)',
    ]);

    // Removing one housing type keeps the remaining housing type
    const afterRemoveApt = applyCriteriaPatch(chips[0]!.removePatch, criteria);
    expect(afterRemoveApt.housingTypes).toEqual(['officetel']);
    expect(afterRemoveApt.deals).toEqual(['jeonse', 'wolse']);

    // Removing deposit cap clears only maxDeposit
    const depositChip = chips.find((c) => c.label.startsWith('Deposit'))!;
    const afterRemoveDeposit = applyCriteriaPatch(depositChip.removePatch, criteria);
    expect(afterRemoveDeposit.budget).toEqual({
      maxSale: 80000,
      maxDeposit: null,
      maxMonthlyRent: 100,
    });

    // Removing a commute removes only that commute label
    const gangnamChip = chips.find((c) => c.label.startsWith('강남역'))!;
    const afterRemoveGangnam = applyCriteriaPatch(gangnamChip.removePatch, criteria);
    expect(afterRemoveGangnam.commutes.map((c) => c.label)).toEqual(['판교역']);
  });
});
