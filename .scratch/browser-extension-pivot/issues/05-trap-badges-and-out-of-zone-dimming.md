# 05: Passive fetch interception, inline Trap badges, & out-of-zone dimming

**What to build:** Detect listing traps and commute reachability directly on `fin.land.naver.com` listings (per ADR 0002). The `MAIN`-world bridge passively intercepts `fin.land.naver.com`'s own `fetch` responses for listing and complex payloads to extract exact coordinates and structured listing fields (deposit, monthly rent, maintenance fee, floor info, description/tags, complex ID, floor area), with DOM text parsing as a fallback. The content script computes opportunistic same-complex `peerMedianEffective240` when at least 3 same-complex peers are present, runs `detectTraps` (`shortTerm`, `partialUnit`, `substandardFloor`, `highMaintenanceFee`) and Turf.js point-in-polygon checks against the active required isochrone intersection, injects inline warning badges onto matching listing cards and detail views, and dims or hides flagged and out-of-zone listings according to `SearchCriteria.hideTraps`.

**Blocked by:** 02: Core domain module mirroring the Lean spec, 03: Native Naver Maps isochrone overlay & commute reachability

**Status:** ready-for-agent

- [ ] Passive `fetch` interception in the `MAIN` world captures listing/complex payloads without issuing extra scraping requests and passes normalized `Listing` + trap-signal records to the content script.
- [ ] Same-complex `peerMedianEffective240` is computed when ≥3 peers exist in the same complex, deal type, and floor-area band, falling back to `none` (keyword-only) otherwise.
- [ ] Matching listing cards and detail views on `fin.land.naver.com` display clear inline warning badges for every detected `Trap` (`shortTerm`, `partialUnit`, `substandardFloor`, `highMaintenanceFee`) and an out-of-zone indicator when outside the required isochrone intersection.
- [ ] Toggling `hideTraps` dims or hides flagged listings immediately and re-applies cleanly as the user scrolls, pans, or loads new listings via `MutationObserver`.
- [ ] Unit tests cover payload normalization, peer-median calculation, DOM fallback parsing, and Turf.js point-in-polygon reachability tagging.
