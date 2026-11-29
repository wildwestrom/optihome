# OptiHome

Conversational housing search assistant.

## Domain Spec Reading Order

The core domain model lives in `spec/` (Lean 4, no Mathlib). Read the spec files in order — each builds on the ones above it:

1. `spec/Spec/Lemma.lean` — Defines the `lemma` macro for internal proof plumbing.
2. `spec/Spec/Housing.lean` — Housing taxonomy: `HousingType`, `Deal`, and geocoded `Precision`.
3. `spec/Spec/Budget.lean` — `FloorSpace`, `Budget`, `Transaction`, and transaction affordability matching (`Budget.matches`).
4. `spec/Spec/Candidate.lean` — `Candidate`, filter-then-group aggregation (`Candidate.fromTransactions`), and candidate invariants.
5. `spec/Spec/Commute.lean` — `Priority`, `CommuteConstraint`, spatial reachability (`isReachable`), and required-only commute filtering (`filterReachable`).
6. `spec/Spec/Outcome.lean` — `SearchOutcome`, default target bounds (`minCandidates`, `maxCandidates`), count classification (`classifyOutcome`), and topic-exhaustion resolution (`resolveOutcome`).
7. `spec/Spec/Relaxation.lean` — `RelaxationAction` and `RelaxationMode` for loosening constraints when too few candidates remain.
