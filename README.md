# OptiHome

Conversational housing search assistant.

## Observations

The basic functionality is in but we need more:

**High priority:**
We need real-time listings from something like Naver 부동산 otherwise we risk just showing extremely cheap outliers for housing when probably none exists. We can still narrow down using past listings. I'm imagining using a continuous space of median housing cost for the quality (floor space, type, neighborhood).

Lower priority:

We can also get data from blogs to figure out what people look for when determining a location for housing and if there are particular quirks of certain apartment complexes people should know about. This is probably going to be very complicated, requiring lots of scraping and maybe even a vector database.

## Domain Spec Reading Order

The core domain model lives in `spec/` (Lean 4, no Mathlib). Read the spec files in order — each builds on the ones above it:

1. `spec/Spec/Lemma.lean` — Defines the `lemma` macro for internal proof plumbing.
2. `spec/Spec/Housing.lean` — Housing taxonomy: `HousingType`, `Deal`, and geocoded `Precision`.
3. `spec/Spec/Budget.lean` — `FloorSpace`, `Budget`, `Transaction`, and transaction affordability matching (`Budget.matches`).
4. `spec/Spec/Candidate.lean` — `Candidate`, filter-then-group aggregation (`Candidate.fromTransactions`), and candidate invariants.
5. `spec/Spec/Commute.lean` — `Priority`, `CommuteConstraint`, spatial reachability (`isReachable`), and required-only commute filtering (`filterReachable`).
6. `spec/Spec/Outcome.lean` — `SearchOutcome`, default target bounds (`minCandidates`, `maxCandidates`), count classification (`classifyOutcome`), and topic-exhaustion resolution (`resolveOutcome`).
7. `spec/Spec/Relaxation.lean` — `RelaxationAction` and `RelaxationMode` for loosening constraints when too few candidates remain.
