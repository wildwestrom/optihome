# 03: Pre-fetch and filter live Naver Land listings (`verifyLiveListings`)

**What to build:** Starting from the very first search, automatically verify ranked candidates against live Naver Land listings (reusing the SQLite cache) before presenting results, so users no longer have to click complex-by-complex only to discover dead listings. Implement `verifyLiveListings` and `classifyVerifiedOutcome` per `Spec.LiveVerification`: scan up to `liveScanCap` (10) candidates stopping once `minCandidates` (3) return `LiveCheckStatus.live`, drop `noListings` candidates, keep `lookupFailed` candidates as `unverified` (counting toward `liveScanCap` but not `minCandidates`), trigger `SearchOutcome.tooFew` relaxation when fewer than 3 verified candidates are found, and display verified candidates with their live listings pre-loaded (plus an optional "verify more" action) while keeping unchecked candidates as map pins.

**Blocked by:** 02: Remove `HousingType.detached` across domain, filters, LLM, and UI

**Status:** ready-for-agent

- [ ] Every search (starting from the first turn) runs `verifyLiveListings` over the ranked candidate pool using cached-or-live Naver Land lookups, stopping once 3 `LiveCheckStatus.live` candidates are found or `liveScanCap` (10) lookups have been performed.
- [ ] Candidates returning `LiveCheckStatus.noListings` (0 live listings matching the active criteria) are removed from the search result; candidates returning `LiveCheckStatus.lookupFailed` (transient network/timeout/browser error) remain in the pool as `unverified` with a clear badge and count toward `liveScanCap` but not toward the 3-verified floor.
- [ ] `classifyVerifiedOutcome` returns `SearchOutcome.tooFew` when fewer than 3 verified candidates are found (triggering relaxation and informing the LLM/user), and evaluates `classifyOutcome` against the remaining pool (`verified + unverified + unchecked`) when 3+ verified candidates are found so large pools still classify as `SearchOutcome.tooMany`.
- [ ] Re-evaluating on a later turn (after re-sorting or relaxing criteria) reuses cached Naver Land responses within TTL and re-filters them against the current criteria rather than permanently banning previously non-matching complexes.
- [ ] The ranked results list shows live-verified candidates with live listing counts/summaries pre-loaded (no extra click needed to inspect live listings) plus an optional action to verify more candidates; unchecked candidates remain visible as map pins.
- [ ] Unit tests verify all `Spec.LiveVerification` invariants (`neverExceedsScanCap`, `stopsAtMinCandidates`, `shortfallIsTooFew`, `sufficientUsesRemainingPool`, `lookupFailed` handling).
