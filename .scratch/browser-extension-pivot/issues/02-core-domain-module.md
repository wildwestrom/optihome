# 02: Core domain module mirroring the Lean spec

**What to build:** Implement the pure, framework-free TypeScript domain layer that faithfully mirrors the Lean specification (`Housing`, `Budget`, `Commute`, `Trap`, `Criteria`): building categories (`HousingType`), deal structures (`Deal`), lease-term and unit-scope classifiers (`LeaseTerm`, `UnitScope`, `classifyLeaseTerm`, `effectiveMonthlyCost240`, `classifyUnitScope`), budget matching (`Budget`, `Listing`), commute constraints (`TransportMode`, `Priority`, `CommuteConstraint`, `isReachable`, `filterReachable`), listing trap detection (`FloorKind`, `Trap`, `isSubstandardFloor`, `isHighMaintenanceFee`, `detectTraps`), and incremental search criteria patching (`SearchCriteria`, `FieldPatch`, `BudgetPatch`, `CommutePatch`, `CriteriaPatch`).

**Blocked by:** 01: Delete legacy Python stack & scaffold MV3 extension tracer bullet

**Status:** ready-for-agent

- [ ] Every core type and function in `spec/Spec/` (`Housing`, `Budget`, `Commute`, `Trap`, `Criteria`) has a matching pure TypeScript counterpart with zero browser/DOM dependencies.
- [ ] Unit tests cover every theorem invariant and concrete `decide` example in `spec/Spec/` (including sale/jeonse/wolse lease-term rules, partial-unit peer-median and keyword rules, rental-only high maintenance fee thresholds, floor-kind classification, `Priority.preferred` non-filtering, and `CriteriaPatch` keep/set/clear + label-keyed commute upserts/removals).
- [ ] All domain unit tests pass under Vitest and strict TypeScript typechecking.
