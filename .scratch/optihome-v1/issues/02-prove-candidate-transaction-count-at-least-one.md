# 02: Prove `Candidate.fromTransactions_transactionCount_atLeastOne`

**What to build:** Prove the open Lean claim `Candidate.fromTransactions_transactionCount_atLeastOne`, establishing that every `Candidate` produced by `Candidate.fromTransactions` aggregates at least one matching transaction (`transactionCount ≥ 1`), without weakening the statement.

**Blocked by:** None (can start immediately)

**Status:** done

- [x] `Candidate.fromTransactions_transactionCount_atLeastOne` is proved with no `sorry` remaining on that theorem.
- [x] `lake build` succeeds with zero errors and zero `missing doc string` warnings.
