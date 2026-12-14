import Spec.Lemma
import Spec.Housing
import Spec.Budget
import Spec.Commute

/-- A three-way update instruction for a single search filter field. -/
inductive FieldPatch (α : Type) where
  /-- Leave the current value unchanged. -/
  | keep
  /-- Replace the current value with a new value. -/
  | set (value : α)
  /-- Remove the current value or reset it to empty. -/
  | clear
  deriving BEq, DecidableEq, Repr

/-- Applies a field patch to an optional value. -/
def FieldPatch.applyOption (patch : FieldPatch α) (current : Option α) : Option α :=
  match patch with
  | .keep => current
  | .set v => some v
  | .clear => none

theorem FieldPatch.applyOption_keep (current : Option α) :
    FieldPatch.applyOption .keep current = current :=
  rfl

theorem FieldPatch.applyOption_clear (current : Option α) :
    FieldPatch.applyOption .clear current = none :=
  rfl

/-- Applies a field patch to a list value, clearing it to an empty list when requested. -/
def FieldPatch.applyList (patch : FieldPatch (List α)) (current : List α) : List α :=
  match patch with
  | .keep => current
  | .set xs => xs
  | .clear => []

/-- Incremental updates to a user's budget limits. -/
structure BudgetPatch where
  /-- Update instruction for the maximum outright purchase price in manwon. -/
  maxSale : FieldPatch Nat := .keep
  /-- Update instruction for the maximum lease deposit in manwon. -/
  maxDeposit : FieldPatch Nat := .keep
  /-- Update instruction for the maximum monthly rent in manwon. -/
  maxMonthlyRent : FieldPatch Nat := .keep
  deriving BEq, DecidableEq, Repr

/-- Applies a budget patch to an existing budget. -/
def BudgetPatch.apply (patch : BudgetPatch) (budget : Budget) : Budget :=
  { maxSale := patch.maxSale.applyOption budget.maxSale
    maxDeposit := patch.maxDeposit.applyOption budget.maxDeposit
    maxMonthlyRent := patch.maxMonthlyRent.applyOption budget.maxMonthlyRent }

/-- Incremental updates to a user's list of commute constraints. -/
structure CommutePatch where
  /-- Whether to remove all existing commute constraints before applying upserts. -/
  clearAll : Bool := false
  /-- Destination labels to remove when not clearing all constraints. -/
  removeLabels : List String := []
  /-- Commute constraints to replace by matching label or append if absent. -/
  upserts : List CommuteConstraint := []
  deriving BEq, DecidableEq, Repr

private def upsertCommute (commutes : List CommuteConstraint) (target : CommuteConstraint) : List CommuteConstraint :=
  if commutes.any (fun c => decide (c.label = target.label)) then
    commutes.map (fun c => if c.label = target.label then target else c)
  else
    commutes ++ [target]

/-- Applies a commute patch by optionally clearing or removing labels, then upserting each constraint by label. -/
def CommutePatch.apply (patch : CommutePatch) (commutes : List CommuteConstraint) : List CommuteConstraint :=
  let base :=
    if patch.clearAll then
      []
    else
      commutes.filter (fun c => !patch.removeLabels.contains c.label)
  patch.upserts.foldl upsertCommute base

theorem CommutePatch.apply_clearAll_noUpserts
    (removeLabels : List String)
    (commutes : List CommuteConstraint) :
    CommutePatch.apply { clearAll := true, removeLabels := removeLabels, upserts := [] } commutes = [] := by
  simp [CommutePatch.apply]

/-- Complete set of active housing search filters for a user session. -/
structure SearchCriteria where
  /-- Allowed residential building types; an empty list places no restriction. -/
  housingTypes : List HousingType := []
  /-- Allowed transaction or lease types; an empty list places no restriction. -/
  deals : List Deal := []
  /-- Spending limits for sale price, deposit, and monthly rent. -/
  budget : Budget
  /-- Minimum acceptable exclusive floor space, if set. -/
  minFloorSpace : Option FloorSpace := none
  /-- Maximum acceptable exclusive floor space, if set. -/
  maxFloorSpace : Option FloorSpace := none
  /-- Active commute constraints for the search. -/
  commutes : List CommuteConstraint := []
  /-- Whether listings flagged with housing traps should be hidden. -/
  hideTraps : Bool := false
  deriving BEq, DecidableEq, Repr

/-- Incremental update payload for modifying active search criteria. -/
structure CriteriaPatch where
  /-- Update instruction for allowed housing types. -/
  housingTypes : FieldPatch (List HousingType) := .keep
  /-- Update instruction for allowed deal types. -/
  deals : FieldPatch (List Deal) := .keep
  /-- Incremental updates to budget limits. -/
  budget : BudgetPatch := {}
  /-- Update instruction for minimum floor space. -/
  minFloorSpace : FieldPatch FloorSpace := .keep
  /-- Update instruction for maximum floor space. -/
  maxFloorSpace : FieldPatch FloorSpace := .keep
  /-- Incremental updates to commute constraints. -/
  commutes : CommutePatch := {}
  /-- Optional replacement value for whether trapped listings are hidden. -/
  hideTraps : Option Bool := none
  deriving BEq, DecidableEq, Repr

/-- Applies a criteria patch to an existing set of search criteria. -/
def CriteriaPatch.apply (patch : CriteriaPatch) (criteria : SearchCriteria) : SearchCriteria :=
  { housingTypes := patch.housingTypes.applyList criteria.housingTypes
    deals := patch.deals.applyList criteria.deals
    budget := patch.budget.apply criteria.budget
    minFloorSpace := patch.minFloorSpace.applyOption criteria.minFloorSpace
    maxFloorSpace := patch.maxFloorSpace.applyOption criteria.maxFloorSpace
    commutes := patch.commutes.apply criteria.commutes
    hideTraps := patch.hideTraps.getD criteria.hideTraps }

theorem CriteriaPatch.apply_empty (criteria : SearchCriteria) :
    CriteriaPatch.apply {} criteria = criteria := by
  cases criteria with
  | mk housingTypes deals budget minFloorSpace maxFloorSpace commutes hideTraps =>
    cases budget
    simp [CriteriaPatch.apply, FieldPatch.applyList, FieldPatch.applyOption, BudgetPatch.apply, CommutePatch.apply]
