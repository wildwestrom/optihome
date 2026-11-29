# 03: Prove `Candidate.fromTransactions_everyCandidate_isAffordable`

**What to build:** Prove the open Lean claim `Candidate.fromTransactions_everyCandidate_isAffordable`, establishing that every `Candidate` produced by `Candidate.fromTransactions` originates from at least one transaction matching its `(locationId, housingType, deal)`, the active `housingTypes` and `deals` filters, `Budget.matches`, and `minFloorSpace` (strictly excluding missing `floorSpace` when `minFloorSpace` is set), without weakening the statement.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] `Candidate.fromTransactions_everyCandidate_isAffordable` is proved with no `sorry` remaining on that theorem.
- [ ] `lake build` succeeds with zero errors and zero `missing doc string` warnings.
