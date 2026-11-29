# 04: Prove `Candidate.fromTransactions_noDuplicateKeys`

**What to build:** Prove the open Lean claim `Candidate.fromTransactions_noDuplicateKeys`, establishing that `Candidate.fromTransactions` never emits two `Candidate`s sharing the same `(locationId, housingType, deal)`, without weakening the statement.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] `Candidate.fromTransactions_noDuplicateKeys` is proved with no `sorry` remaining on that theorem.
- [ ] `lake build` succeeds with zero errors and zero `missing doc string` warnings.
