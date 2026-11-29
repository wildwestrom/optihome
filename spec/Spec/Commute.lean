import Spec.Lemma
import Spec.Candidate

/-- Whether a commute constraint filters candidates out or only informs ranking and trade-offs. -/
inductive Priority where
  /-- Must be satisfied by every returned candidate. -/
  | required
  /-- Never filters out a candidate; used only for ranking and trade-offs. -/
  | preferred
  deriving BEq, DecidableEq, Repr

/-- A commute requirement to a destination within a maximum travel time. -/
structure CommuteConstraint where
  /-- Human-readable name for the destination (such as a workplace or school). -/
  label : String
  /-- Maximum acceptable travel time in minutes. -/
  maxTravelMinutes : Nat
  /-- Whether this commute constraint is required or preferred. -/
  priority : Priority
  deriving BEq, DecidableEq, Repr

/-- Checks whether a location satisfies every required commute constraint; `satisfies` is a stand-in for geometric isochrone containment computed by the shell. -/
def isReachable
    (satisfies : Nat → CommuteConstraint → Bool)
    (constraints : List CommuteConstraint)
    (locationId : Nat) : Bool :=
  (constraints.filter (fun c => decide (c.priority = Priority.required))).all (satisfies locationId)

/-- Keeps only candidates whose location lies in the intersection of all required commute constraints; preferred constraints never remove candidates. -/
def filterReachable
    (satisfies : Nat → CommuteConstraint → Bool)
    (constraints : List CommuteConstraint)
    (candidates : List Candidate) : List Candidate :=
  candidates.filter (fun cand => isReachable satisfies constraints cand.locationId)

theorem isReachable_iff_allRequiredSatisfied
    (satisfies : Nat → CommuteConstraint → Bool)
    (constraints : List CommuteConstraint)
    (locationId : Nat) :
    isReachable satisfies constraints locationId = true ↔
      ∀ c ∈ constraints, c.priority = Priority.required → satisfies locationId c = true := by
  simp [isReachable, List.all_eq_true, Decidable.imp_iff_not_or]

theorem filterReachable_preferredNeverFilters
    (satisfies : Nat → CommuteConstraint → Bool)
    (constraint : CommuteConstraint)
    (constraints : List CommuteConstraint)
    (candidates : List Candidate)
    (hpref : constraint.priority = Priority.preferred) :
    filterReachable satisfies (constraint :: constraints) candidates =
      filterReachable satisfies constraints candidates := by
  simp [filterReachable, isReachable, hpref]

theorem filterReachable_emptyWhenRequiredIntersectionEmpty
    (satisfies : Nat → CommuteConstraint → Bool)
    (constraints : List CommuteConstraint)
    (candidates : List Candidate)
    (hempty : ∀ loc, ¬ ∀ c ∈ constraints, c.priority = Priority.required → satisfies loc c = true) :
    filterReachable satisfies constraints candidates = [] := by
  simp only [filterReachable, List.filter_eq_nil_iff]
  intro cand _ hreach
  exact hempty cand.locationId ((isReachable_iff_allRequiredSatisfied satisfies constraints cand.locationId).mp hreach)
