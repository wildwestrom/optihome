# 06: Multi-POI `CommuteConstraint` Intersection & `preferred` Ranking

**What to build:** Extend the search pipeline and map to support multiple `CommuteConstraint`s, each marked as `required` or `preferred`. Compute the geometric intersection of all `required` isochrone polygons using `shapely` before querying the housing database, render individual isochrones and their intersection on the map, treat an empty `required` intersection cleanly as `0` candidates (`SearchOutcome.tooFew`), and use `preferred` constraints solely to rank `Candidate`s without ever filtering them out.

**Blocked by:** 05 (Single-POI Commute & Budget Search Rendered on the Map)

**Status:** ready-for-agent

- [ ] Multiple `required` `CommuteConstraint`s are intersected via `shapely`, and only `Candidate`s inside the intersection are returned.
- [ ] When `required` isochrones do not intersect, the pipeline returns `0` candidates and classifies the result as `SearchOutcome.tooFew` without crashing or querying an invalid geometry.
- [ ] Adding a `preferred` `CommuteConstraint` never removes any `Candidate` from the result set and improves the ranking of `Candidate`s that satisfy it.
- [ ] The map overlays individual commute isochrones alongside the active `required` intersection and resulting `Candidate` points.
- [ ] Automated tests verify intersection geometry, empty-intersection handling, and `preferred`-constraint non-filtering/ranking.
