export {
  DEALS,
  HOUSING_TYPES,
  LEASE_TERMS,
  UNIT_SCOPES,
  type Deal,
  type HousingType,
  type LeaseTerm,
  type UnitScope,
} from './housing';

export {
  budgetMatches,
  classifyLeaseTerm,
  classifyUnitScope,
  effectiveMonthlyCost240,
  type Budget,
  type FloorSpace,
  type Listing,
} from './budget';

export {
  DEFAULT_TRANSPORT_MODE,
  PRIORITIES,
  TRANSPORT_MODES,
  createCommuteConstraint,
  filterReachable,
  isReachable,
  type CommuteConstraint,
  type CommuteConstraintInput,
  type CommuteSatisfactionPredicate,
  type Priority,
  type TransportMode,
} from './commute';

export {
  FLOOR_KINDS,
  TRAPS,
  detectTraps,
  isHighMaintenanceFee,
  isSubstandardFloor,
  type FloorKind,
  type Trap,
} from './trap';

export {
  FIELD_CLEAR,
  FIELD_KEEP,
  applyBudgetPatch,
  applyCommutePatch,
  applyCriteriaPatch,
  applyListPatch,
  applyOptionPatch,
  createEmptySearchCriteria,
  setField,
  type BudgetPatch,
  type CommutePatch,
  type CriteriaPatch,
  type FieldPatch,
  type SearchCriteria,
} from './criteria';
