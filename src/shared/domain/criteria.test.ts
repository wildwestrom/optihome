import { describe, expect, it } from 'vitest';
import type { Budget } from './budget';
import type { CommuteConstraint } from './commute';
import {
  FIELD_CLEAR,
  FIELD_KEEP,
  applyBudgetPatch,
  applyCommutePatch,
  applyCriteriaPatch,
  applyListPatch,
  applyOptionPatch,
  createEmptySearchCriteria,
  setField,
  type CriteriaPatch,
  type SearchCriteria,
} from './criteria';

describe('FieldPatch helpers', () => {
  it('applies keep, set, and clear to optional values (applyOption_keep, applyOption_clear)', () => {
    expect(applyOptionPatch(FIELD_KEEP, 50000)).toBe(50000);
    expect(applyOptionPatch(FIELD_KEEP, null)).toBeNull();
    expect(applyOptionPatch(setField(30000), 50000)).toBe(30000);
    expect(applyOptionPatch(setField(30000), null)).toBe(30000);
    expect(applyOptionPatch(FIELD_CLEAR, 50000)).toBeNull();
    expect(applyOptionPatch(FIELD_CLEAR, null)).toBeNull();
  });

  it('applies keep, set, and clear to list values', () => {
    expect(applyListPatch(FIELD_KEEP, ['apartment', 'villa'])).toEqual([
      'apartment',
      'villa',
    ]);
    expect(applyListPatch(setField(['officetel']), ['apartment'])).toEqual([
      'officetel',
    ]);
    expect(applyListPatch(FIELD_CLEAR, ['apartment', 'villa'])).toEqual([]);
  });
});

describe('applyBudgetPatch', () => {
  const initial: Budget = {
    maxSale: 120000,
    maxDeposit: 50000,
    maxMonthlyRent: 150,
  };

  it('keeps unchanged fields, updates set fields, and nulls cleared fields', () => {
    expect(applyBudgetPatch({}, initial)).toEqual(initial);
    expect(
      applyBudgetPatch(
        {
          maxSale: FIELD_CLEAR,
          maxDeposit: setField(30000),
          // maxMonthlyRent omitted -> keep
        },
        initial,
      ),
    ).toEqual({
      maxSale: null,
      maxDeposit: 30000,
      maxMonthlyRent: 150,
    });
  });
});

describe('applyCommutePatch', () => {
  const work: CommuteConstraint = {
    label: 'Work',
    maxTravelMinutes: 30,
    priority: 'required',
    transportMode: 'publicTransit',
  };
  const school: CommuteConstraint = {
    label: 'School',
    maxTravelMinutes: 25,
    priority: 'required',
    transportMode: 'walking',
  };
  const gym: CommuteConstraint = {
    label: 'Gym',
    maxTravelMinutes: 15,
    priority: 'preferred',
    transportMode: 'cycling',
  };

  it('returns empty list when clearAll is true and upserts is empty (apply_clearAll_noUpserts)', () => {
    expect(
      applyCommutePatch(
        { clearAll: true, removeLabels: ['Work'], upserts: [] },
        [work, school, gym],
      ),
    ).toEqual([]);
  });

  it('clears all existing constraints before applying upserts when clearAll is true', () => {
    expect(
      applyCommutePatch({ clearAll: true, upserts: [gym] }, [work, school]),
    ).toEqual([gym]);
  });

  it('removes matching labels and upserts by label in-place or appends when absent', () => {
    const updatedWork: CommuteConstraint = {
      ...work,
      maxTravelMinutes: 45,
      transportMode: 'driving',
    };

    const result = applyCommutePatch(
      {
        removeLabels: ['School'],
        upserts: [updatedWork, gym],
      },
      [work, school],
    );

    expect(result).toEqual([updatedWork, gym]);
  });

  it('preserves position when replacing an existing label and applies sequential upserts in order', () => {
    const updatedWork1: CommuteConstraint = { ...work, maxTravelMinutes: 40 };
    const updatedWork2: CommuteConstraint = { ...work, maxTravelMinutes: 20 };

    const result = applyCommutePatch(
      { upserts: [updatedWork1, updatedWork2] },
      [work, school],
    );

    expect(result).toEqual([updatedWork2, school]);
  });
});

describe('applyCriteriaPatch', () => {
  const populated: SearchCriteria = {
    housingTypes: ['apartment', 'officetel'],
    deals: ['jeonse', 'wolse'],
    budget: { maxSale: null, maxDeposit: 50000, maxMonthlyRent: 120 },
    minFloorSpace: 33,
    maxFloorSpace: 84,
    commutes: [
      {
        label: 'Gangnam',
        maxTravelMinutes: 35,
        priority: 'required',
        transportMode: 'publicTransit',
      },
    ],
    hideTraps: true,
  };

  it('is a no-op for an empty patch (CriteriaPatch.apply_empty)', () => {
    expect(applyCriteriaPatch({}, populated)).toEqual(populated);
    const empty = createEmptySearchCriteria();
    expect(applyCriteriaPatch({}, empty)).toEqual(empty);
  });

  it('applies incremental field, budget, floor space, commute, and hideTraps updates', () => {
    const patch: CriteriaPatch = {
      housingTypes: setField(['villa']),
      deals: FIELD_CLEAR,
      budget: {
        maxSale: setField(90000),
        maxMonthlyRent: FIELD_CLEAR,
      },
      minFloorSpace: FIELD_CLEAR,
      maxFloorSpace: setField(60),
      commutes: {
        upserts: [
          {
            label: 'Pangyo',
            maxTravelMinutes: 30,
            priority: 'preferred',
            transportMode: 'driving',
          },
        ],
      },
      hideTraps: false,
    };

    expect(applyCriteriaPatch(patch, populated)).toEqual({
      housingTypes: ['villa'],
      deals: [],
      budget: { maxSale: 90000, maxDeposit: 50000, maxMonthlyRent: null },
      minFloorSpace: null,
      maxFloorSpace: 60,
      commutes: [
        {
          label: 'Gangnam',
          maxTravelMinutes: 35,
          priority: 'required',
          transportMode: 'publicTransit',
        },
        {
          label: 'Pangyo',
          maxTravelMinutes: 30,
          priority: 'preferred',
          transportMode: 'driving',
        },
      ],
      hideTraps: false,
    });
  });

  it('keeps current hideTraps when patch.hideTraps is null or undefined', () => {
    expect(applyCriteriaPatch({ hideTraps: null }, populated).hideTraps).toBe(true);
    expect(applyCriteriaPatch({}, populated).hideTraps).toBe(true);
  });
});
