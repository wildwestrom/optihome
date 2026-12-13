# 05: Add candidate sorting (`SortCriterion`) including `shortestCommute` via TravelTime Time Filter

**What to build:** Let users sort candidates by `default`, `shortestCommute` (optionally targeting a specific destination label), `lowestPrice`, or `largestFloorSpace` — via natural language in chat (e.g. "최소 통근시간으로 정렬해주세요") or a UI sort selector — matching `Spec.Sorting`. Power `shortestCommute` with TravelTime's Time Filter API (cached in SQLite, with straight-line distance fallback if unavailable) and display per-candidate commute durations on ranked results.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] `SortCriterion` (`default`, `shortestCommute(destinationLabel)`, `lowestPrice`, `largestFloorSpace`), `commuteKey`, and `sortCandidates` match `Spec.Sorting`:
  - `default` ranks by matched `Priority.preferred` count descending, then `transactionCount` descending.
  - `shortestCommute` minimizes maximum travel minutes across `Priority.required` constraints (tie-breaking by sum of minutes), falling back to `Priority.preferred` or `default` when no required constraints exist, supporting optional `destinationLabel` targeting (matching `required` or `preferred`), and placing candidates with missing travel times strictly last.
  - `lowestPrice` groups by `Deal` (`wolse`, `jeonse`, `sale`), sorting `wolse` by `latestMonthlyRentManwon` ascending then `latestAmountManwon` ascending, and `jeonse`/`sale` by `latestAmountManwon` ascending.
  - `largestFloorSpace` sorts by `latestFloorSpace` descending with missing floor space (`none`) strictly last.
  - All non-default criteria break ties using `default` ordering and preserve a permutation of the input candidates.
- [ ] TravelTime's Time Filter API computes per-candidate transit/driving `travelMinutes` (cached in SQLite), falling back to straight-line distance only if the API is unavailable.
- [ ] Natural-language sort requests in chat update the active `SortCriterion` and re-order candidates immediately without requiring new filter constraints.
- [ ] A manual sort selector in the results UI reflects and updates the active `SortCriterion`, and ranked cards display computed commute durations when available.
- [ ] Unit and oracle tests verify `sortCandidates` and `commuteKey` against all `Spec.Sorting` claims.
