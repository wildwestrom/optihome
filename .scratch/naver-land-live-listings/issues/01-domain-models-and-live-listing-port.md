# 01: Domain Models, Criteria Filtering, and LiveListingProvider Port

**What to build:** Define the pure domain types for active Naver Land listings (`LiveListing`, `LiveListingFetchResult`, `LiveListingsState`, `LiveListingsStatus`), a pure criteria-matching filter function (`filter_live_listings`), and the `LiveListingProvider` / `DiagnosticLiveListingProvider` port interfaces in `src/optihome/ports/listings.py`. Filtering must reuse OptiHome's existing `Budget` and minimum floor-space semantics so the cache can store *all* active listings for a building while the UI displays *only* listings fitting the user's active `SearchCriteria`.

**Blocked by:** None

**Status:** ready-for-agent

- [ ] `LiveListing` (frozen dataclass with `article_id`, `housing_type`, `deal`, `amount_manwon`, `monthly_rent_manwon`, `floor_space_m2`, `floor_info`, `building_name`, `complex_id`, `listing_url`, `broker_office`, `feature`) and `LiveListingsStatus` (`IDLE`, `READY`, `UNAVAILABLE`, `FAILED`) + `LiveListingsState` (including `listings`, `total_cached_count`, `fetched_at`, `cache_hit`, `error`) are defined in `src/optihome/domain/` and re-exported from `optihome.domain`.
- [ ] A pure `filter_live_listings(listings, *, criteria)` function filters cached building listings strictly to those matching `criteria.deals` (when set), `criteria.budget` (using the same sale/jeonse/wolse rules as `Budget.matches`), and `criteria.min_floor_space` (excluding missing/NaN areas when set).
- [ ] `LiveListingProvider` and `DiagnosticLiveListingProvider` protocols + `LiveListingError` and `LiveListingDiagnostics` are defined in `src/optihome/ports/listings.py` and `src/optihome/domain/diagnostics.py`, supporting `fetch_listings(candidate, *, force_refresh=False)` and a side-effect-free `get_cached_listings(candidate)` peek.
- [ ] Canonical JSON serialization in `src/optihome/domain/serialization.py` handles `LiveListing`, `LiveListingsState`, and `LiveListingDiagnostics`.
- [ ] Unit tests cover domain invariants, `filter_live_listings` across all deal types and edge cases (missing floor space, wolse deposit+rent, empty deals), and serialization.
