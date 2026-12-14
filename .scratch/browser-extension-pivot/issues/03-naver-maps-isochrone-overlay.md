# 03: Native Naver Maps isochrone overlay & commute reachability

**What to build:** Deliver the end-to-end commute isochrone pipeline on `fin.land.naver.com/map` (per ADR 0002). Given a list of `CommuteConstraint`s, the background service worker resolves Korean destination labels via Naver Geocoding and fetches travel-time isochrone polygons from TravelTime (`publicTransit`, `driving`, `walking`, `cycling`, defaulting to `publicTransit` with next weekday 09:00 KST arrival). Client-side geometry via Turf.js intersects all `Priority.required` polygons into a single reachable zone while keeping `Priority.preferred` polygons as soft overlays. The `MAIN`-world bridge locates `fin.land.naver.com`'s live `naver.maps.Map` instance (`mainMap.map`), renders the required intersection and distinct preferred overlays natively via `new naver.maps.Polygon(...)`, pans and zooms the map to fit the reachable zone, and cleanly removes/replaces polygons when constraints change or are cleared.

**Blocked by:** 01: Delete legacy Python stack & scaffold MV3 extension tracer bullet, 02: Core domain module mirroring the Lean spec

**Status:** ready-for-agent

- [ ] Background service worker geocodes Korean destination names via Naver Geocoding and fetches GeoJSON isochrones from TravelTime for all four `TransportMode` variants (arrival fixed to next weekday 09:00 KST).
- [ ] Multiple `Priority.required` isochrones are intersected via Turf.js; an empty required intersection is surfaced cleanly to the UI without crashing.
- [ ] `Priority.preferred` isochrones render in a visually distinct soft overlay style and never shrink the required reachable zone.
- [ ] The `MAIN`-world bridge draws, updates, and clears native `naver.maps.Polygon` overlays on `fin.land.naver.com`'s live map instance and pans/zooms to fit the active zone.
- [ ] Unit tests cover TravelTime/Naver request/response mapping, multi-constraint intersection logic, and empty-intersection handling.
