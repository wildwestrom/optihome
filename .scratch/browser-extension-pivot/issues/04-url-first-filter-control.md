# 04: fin.land.naver.com URL-first filter control & two-way sync

**What to build:** Connect `SearchCriteria` to `fin.land.naver.com/map`'s native search filters (per ADR 0003). Applying `SearchCriteria` maps `housingTypes` (`apartment`, `villa`, `officetel`, `house`), `deals` (`sale`, `jeonse`, `wolse`), `budget` (`maxSale`, `maxDeposit`, `maxMonthlyRent`), and floor space (`minFloorSpace`, `maxFloorSpace`) into `fin.land.naver.com/map`'s URL query parameters and SPA state first, falling back to DOM popover automation only for filters not exposed in the URL. Reading the current page URL parses active Naver Land filters back into `SearchCriteria` so manual filter changes made by the user in Naver Land's UI are preserved instead of overwritten.

**Blocked by:** 01: Delete legacy Python stack & scaffold MV3 extension tracer bullet, 02: Core domain module mirroring the Lean spec

**Status:** ready-for-agent

- [ ] `SearchCriteria` fields (`housingTypes`, `deals`, `budget`, `minFloorSpace`, `maxFloorSpace`) serialize accurately into `fin.land.naver.com/map`'s URL parameters and trigger the page to refresh its displayed listings without a full hard reload when possible.
- [ ] Any supported filter not representable in the URL is applied cleanly via DOM filter popover fallback.
- [ ] Parsing the current `fin.land.naver.com/map` URL recovers manual user filter edits into `SearchCriteria` without losing existing commute constraints or `hideTraps` state.
- [ ] Unit tests verify round-trip serialization and parsing between `SearchCriteria` and `fin.land.naver.com/map` URL parameters across all `HousingType` and `Deal` combinations.
