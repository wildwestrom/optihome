import Spec.Lemma
import Spec.Budget

/-- The travel mode used to compute a commute area from a destination. -/
inductive TransportMode where
  /-- Subway, bus, and rail transit network. -/
  | publicTransit
  /-- Private car travel along the road network. -/
  | driving
  /-- Travel on foot. -/
  | walking
  /-- Travel by bicycle. -/
  | cycling
  deriving BEq, DecidableEq, Repr

/-- Whether a commute constraint filters listings out or only appears as a visual overlay. -/
inductive Priority where
  /-- Must be satisfied by every returned listing. -/
  | required
  /-- Visual map overlay only; never dims or filters listings. -/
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
  /-- Travel mode for the commute; arrival time is fixed in the shell to the next weekday at 09:00 KST. -/
  transportMode : TransportMode := .publicTransit
  deriving BEq, DecidableEq, Repr

/-- Checks whether a location satisfies every required commute constraint; `satisfies` is a stand-in for geometric isochrone containment computed by the shell. -/
def isReachable
    (satisfies : Nat → CommuteConstraint → Bool)
    (constraints : List CommuteConstraint)
    (locationId : Nat) : Bool :=
  (constraints.filter (fun c => decide (c.priority = Priority.required))).all (satisfies locationId)

/-- Keeps only listings whose location lies in the intersection of all required commute constraints; preferred constraints never remove listings. -/
def filterReachable
    (satisfies : Nat → CommuteConstraint → Bool)
    (constraints : List CommuteConstraint)
    (listings : List Listing) : List Listing :=
  listings.filter (fun listing => isReachable satisfies constraints listing.locationId)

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
    (listings : List Listing)
    (hpref : constraint.priority = Priority.preferred) :
    filterReachable satisfies (constraint :: constraints) listings =
      filterReachable satisfies constraints listings := by
  simp [filterReachable, isReachable, hpref]

theorem filterReachable_emptyWhenRequiredIntersectionEmpty
    (satisfies : Nat → CommuteConstraint → Bool)
    (constraints : List CommuteConstraint)
    (listings : List Listing)
    (hempty : ∀ loc, ¬ ∀ c ∈ constraints, c.priority = Priority.required → satisfies loc c = true) :
    filterReachable satisfies constraints listings = [] := by
  simp only [filterReachable, List.filter_eq_nil_iff]
  intro listing _ hreach
  exact hempty listing.locationId ((isReachable_iff_allRequiredSatisfied satisfies constraints listing.locationId).mp hreach)
