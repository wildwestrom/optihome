# 05: Single-POI Commute & Budget Search Rendered on the Map

**What to build:** Deliver the first end-to-end tracer bullet from user search inputs to map pins. From a starter wizard step capturing a single destination, commute limit, `Budget`, optional `HousingType` / `Deal` filters, and optional `minFloorSpace`, geocode the destination through a `Geocoder` interface backed by Naver Geocoder, fetch the commute isochrone via TravelTime, cache both external API responses in a local SQLite cache, query the housing database inside the isochrone polygon, filter and deduplicate transactions into `Candidate`s matching the Lean spec (`Candidate.fromTransactions` and `classifyOutcome`), and display the isochrone polygon plus all resulting `Candidate` points (with marker clustering when dense) on the `streamlit-folium` map regardless of `SearchOutcome`.

**Blocked by:** 01 (Nix Flake, `uv` Workspace, and Launching Streamlit Shell), 02 (Prove `Candidate.fromTransactions_transactionCount_atLeastOne`), 03 (Prove `Candidate.fromTransactions_everyCandidate_isAffordable`), 04 (Prove `Candidate.fromTransactions_noDuplicateKeys`)

**Status:** ready-for-agent

- [ ] Entering a workplace location, commute limit, and `Budget` geocodes via Naver Geocoder (using the NCP env keys), fetches a TravelTime isochrone, and plots both the isochrone polygon and matching `Candidate` pins on the map.
- [ ] Repeated geocoding and isochrone requests with identical normalized parameters hit the local SQLite cache instead of calling external APIs again.
- [ ] Candidate filtering and grouping enforce the Lean spec's rules: `Budget.matches`, unset (`None`) vs empty (`[]`) `housingTypes`/`deals` distinction, strict exclusion of missing `floorSpace` when `minFloorSpace` is set, and deduplication by `(locationId, housingType, deal)`.
- [ ] All geocoded `Precision` levels (`jibun` through `dong`) are included by default and preserved on each `Candidate`.
- [ ] `Candidate` pins are always rendered on the map regardless of whether `classifyOutcome` returns `tooFew`, `targetReached`, or `tooMany`.
- [ ] Automated tests verify core filtering, grouping, outcome classification, and SQLite API caching without live network calls.
