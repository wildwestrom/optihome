import Spec.Lemma
import Spec.Commute

/-- The result band of a candidate search, which drives whether the assistant relaxes constraints, presents results, or asks a narrowing question. -/
inductive SearchOutcome where
  /-- Fewer than the minimum candidate count (3); presents any available candidates immediately alongside constraint relaxation. -/
  | tooFew
  /-- Within the target candidate range (3 to 10); presents ranked candidates without prompting for narrowing or relaxation. -/
  | targetReached
  /-- More than the maximum candidate count (10); presents the top 10 candidates immediately while offering an optional narrowing question, falling back to the target-reached outcome once no unanswered topics remain. -/
  | tooMany
  deriving BEq, DecidableEq, Repr

/-- Default lower bound on the target number of candidates. -/
def minCandidates : Nat := 3

/-- Default upper bound on the target number of candidates. -/
def maxCandidates : Nat := 10

/-- Classifies a candidate count against the target lower and upper bounds. -/
def classifyOutcome (minC maxC count : Nat) : SearchOutcome :=
  if count < minC then
    .tooFew
  else if count ≤ maxC then
    .targetReached
  else
    .tooMany

theorem classifyOutcome_zero_is_tooFew
    (minC maxC : Nat)
    (hmin : minC ≥ 1) :
    classifyOutcome minC maxC 0 = SearchOutcome.tooFew := by
  unfold classifyOutcome
  have h : 0 < minC := by omega
  simp [h]

theorem classifyOutcome_partitionsAllCounts
    (minC maxC count : Nat)
    (hbounds : minC ≤ maxC) :
    (classifyOutcome minC maxC count = SearchOutcome.tooFew ↔ count < minC) ∧
    (classifyOutcome minC maxC count = SearchOutcome.targetReached ↔ minC ≤ count ∧ count ≤ maxC) ∧
    (classifyOutcome minC maxC count = SearchOutcome.tooMany ↔ count > maxC) := by
  unfold classifyOutcome
  split
  · simp; omega
  · split <;> simp <;> omega

theorem classifyOutcome_emptyRequiredIntersection_is_tooFew
    (satisfies : Nat → CommuteConstraint → Bool)
    (constraints : List CommuteConstraint)
    (candidates : List Candidate)
    (minC maxC : Nat)
    (hmin : minC ≥ 1)
    (hempty : ∀ loc, ¬ ∀ c ∈ constraints, c.priority = Priority.required → satisfies loc c = true) :
    classifyOutcome minC maxC (filterReachable satisfies constraints candidates).length =
      SearchOutcome.tooFew := by
  rw [filterReachable_emptyWhenRequiredIntersectionEmpty satisfies constraints candidates hempty]
  exact classifyOutcome_zero_is_tooFew minC maxC hmin

/-- Resolves a numeric search outcome against whether unanswered narrowing topics remain; `tooMany` falls back to `targetReached` once no unanswered topics remain. -/
def resolveOutcome (outcome : SearchOutcome) (hasUnansweredTopics : Bool) : SearchOutcome :=
  match outcome, hasUnansweredTopics with
  | .tooMany, false => .targetReached
  | o, _ => o

theorem resolveOutcome_tooMany_exhausted_is_targetReached :
    resolveOutcome SearchOutcome.tooMany false = SearchOutcome.targetReached := by
  decide

theorem resolveOutcome_withUnansweredTopics_unchanged (outcome : SearchOutcome) :
    resolveOutcome outcome true = outcome := by
  cases outcome <;> rfl

theorem resolveOutcome_neverTooMany_whenExhausted (outcome : SearchOutcome) :
    resolveOutcome outcome false ≠ SearchOutcome.tooMany := by
  cases outcome <;> decide
