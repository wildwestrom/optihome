import type { Budget, FloorSpace } from './budget';
import type { CommuteConstraint } from './commute';
import type { Deal, HousingType } from './housing';

/**
 * Three-way update instruction for a single search filter field.
 * Mirrors `Spec.Criteria.FieldPatch`.
 */
export type FieldPatch<T> =
  | { readonly kind: 'keep' }
  | { readonly kind: 'set'; readonly value: T }
  | { readonly kind: 'clear' };

export const FIELD_KEEP: { readonly kind: 'keep' } = { kind: 'keep' };
export const FIELD_CLEAR: { readonly kind: 'clear' } = { kind: 'clear' };

export function setField<T>(value: T): FieldPatch<T> {
  return { kind: 'set', value };
}

/**
 * Applies a field patch to an optional (`T | null`) value.
 * Mirrors `Spec.Criteria.FieldPatch.applyOption`.
 */
export function applyOptionPatch<T>(
  patch: FieldPatch<T>,
  current: T | null,
): T | null {
  switch (patch.kind) {
    case 'keep':
      return current;
    case 'set':
      return patch.value;
    case 'clear':
      return null;
  }
}

/**
 * Applies a field patch to a list value, clearing it to an empty list when requested.
 * Mirrors `Spec.Criteria.FieldPatch.applyList`.
 */
export function applyListPatch<T>(
  patch: FieldPatch<readonly T[]>,
  current: readonly T[],
): T[] {
  switch (patch.kind) {
    case 'keep':
      return [...current];
    case 'set':
      return [...patch.value];
    case 'clear':
      return [];
  }
}

/**
 * Incremental updates to a user's budget limits. Omitted fields default to `keep`.
 * Mirrors `Spec.Criteria.BudgetPatch`.
 */
export interface BudgetPatch {
  readonly maxSale?: FieldPatch<number>;
  readonly maxDeposit?: FieldPatch<number>;
  readonly maxMonthlyRent?: FieldPatch<number>;
}

/**
 * Applies a budget patch to an existing budget.
 * Mirrors `Spec.Criteria.BudgetPatch.apply`.
 */
export function applyBudgetPatch(patch: BudgetPatch, budget: Budget): Budget {
  return {
    maxSale: applyOptionPatch(patch.maxSale ?? FIELD_KEEP, budget.maxSale),
    maxDeposit: applyOptionPatch(
      patch.maxDeposit ?? FIELD_KEEP,
      budget.maxDeposit,
    ),
    maxMonthlyRent: applyOptionPatch(
      patch.maxMonthlyRent ?? FIELD_KEEP,
      budget.maxMonthlyRent,
    ),
  };
}

/**
 * Incremental updates to a user's list of commute constraints.
 * Mirrors `Spec.Criteria.CommutePatch`.
 */
export interface CommutePatch {
  readonly clearAll?: boolean;
  readonly removeLabels?: readonly string[];
  readonly upserts?: readonly CommuteConstraint[];
}

function upsertCommute(
  commutes: readonly CommuteConstraint[],
  target: CommuteConstraint,
): CommuteConstraint[] {
  if (commutes.some((c) => c.label === target.label)) {
    return commutes.map((c) => (c.label === target.label ? target : c));
  }
  return [...commutes, target];
}

/**
 * Applies a commute patch by optionally clearing or removing labels, then
 * upserting each constraint by label.
 * Mirrors `Spec.Criteria.CommutePatch.apply`.
 */
export function applyCommutePatch(
  patch: CommutePatch,
  commutes: readonly CommuteConstraint[],
): CommuteConstraint[] {
  const clearAll = patch.clearAll ?? false;
  const removeLabels = patch.removeLabels ?? [];
  const upserts = patch.upserts ?? [];

  const base = clearAll
    ? []
    : commutes.filter((c) => !removeLabels.includes(c.label));

  return upserts.reduce<CommuteConstraint[]>(upsertCommute, base);
}

/**
 * Complete set of active housing search filters for a user session.
 * Mirrors `Spec.Criteria.SearchCriteria`.
 */
export interface SearchCriteria {
  readonly housingTypes: readonly HousingType[];
  readonly deals: readonly Deal[];
  readonly budget: Budget;
  readonly minFloorSpace: FloorSpace | null;
  readonly maxFloorSpace: FloorSpace | null;
  readonly commutes: readonly CommuteConstraint[];
  readonly hideTraps: boolean;
}

export function createEmptySearchCriteria(): SearchCriteria {
  return {
    housingTypes: [],
    deals: [],
    budget: {
      maxSale: null,
      maxDeposit: null,
      maxMonthlyRent: null,
    },
    minFloorSpace: null,
    maxFloorSpace: null,
    commutes: [],
    hideTraps: false,
  };
}

/**
 * Incremental update payload for modifying active search criteria.
 * Mirrors `Spec.Criteria.CriteriaPatch`.
 */
export interface CriteriaPatch {
  readonly housingTypes?: FieldPatch<readonly HousingType[]>;
  readonly deals?: FieldPatch<readonly Deal[]>;
  readonly budget?: BudgetPatch;
  readonly minFloorSpace?: FieldPatch<FloorSpace>;
  readonly maxFloorSpace?: FieldPatch<FloorSpace>;
  readonly commutes?: CommutePatch;
  readonly hideTraps?: boolean | null;
}

/**
 * Applies a criteria patch to an existing set of search criteria.
 * Mirrors `Spec.Criteria.CriteriaPatch.apply`.
 */
export function applyCriteriaPatch(
  patch: CriteriaPatch,
  criteria: SearchCriteria,
): SearchCriteria {
  return {
    housingTypes: applyListPatch(
      patch.housingTypes ?? FIELD_KEEP,
      criteria.housingTypes,
    ),
    deals: applyListPatch(patch.deals ?? FIELD_KEEP, criteria.deals),
    budget: applyBudgetPatch(patch.budget ?? {}, criteria.budget),
    minFloorSpace: applyOptionPatch(
      patch.minFloorSpace ?? FIELD_KEEP,
      criteria.minFloorSpace,
    ),
    maxFloorSpace: applyOptionPatch(
      patch.maxFloorSpace ?? FIELD_KEEP,
      criteria.maxFloorSpace,
    ),
    commutes: applyCommutePatch(patch.commutes ?? {}, criteria.commutes),
    hideTraps: patch.hideTraps ?? criteria.hideTraps,
  };
}
