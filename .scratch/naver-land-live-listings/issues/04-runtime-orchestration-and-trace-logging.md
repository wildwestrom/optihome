# 04: Wire Live Listings Into OptiHomeRuntime, WizardState, and RunLogger

**What to build:** Integrate `CachedLiveListingProvider` + `NaverLandListingProvider` into `OptiHomeRuntime` (sharing the single `SqliteApiCache`), track per-selected-candidate `LiveListingsState` on `WizardState`, apply `filter_live_listings` against the active `SearchCriteria`, and log structured `live_listings` diagnostic/error trace events to `RunLogger` — mirroring the `NeighborhoodAssessment` orchestration seam.

**Blocked by:** 02 (Persistent Building-Level Listing Cache with Single-Candidate Cache Bust), 03 (Isolated Headless Playwright Scraper Adapter Using System Helium Browser)

**Status:** ready-for-agent

- [ ] `OptiHomeRuntime` accepts an optional `live_listing_provider` (defaulting to `NaverLandListingProvider()` wrapped in `CachedLiveListingProvider` bound to `self._api_cache`) and shuts down its browser resources cleanly in `OptiHomeRuntime.shutdown()`.
- [ ] `WizardState` stores `live_listings: LiveListingsState` (resetting when selection changes, and auto-populating via side-effect-free `get_cached_listings` when selecting a previously scraped candidate — filtered against current `state.criteria`).
- [ ] `OptiHomeRuntime.fetch_live_listings(state, *, force_refresh=False)` orchestrates on-demand fetching and single-candidate cache busting:
  - Fetches unfiltered building listings from the cached provider (busting only that candidate when `force_refresh=True`).
  - Filters returned listings strictly against `state.criteria` using `filter_live_listings`, preserving `total_cached_count` and `fetched_at` metadata.
  - Catches `LiveListingError` into `LiveListingsState(status=FAILED, error=...)` and logs structured `live_listings` diagnostic and error events to `RunLogger`.
- [ ] Re-running search or changing criteria on a session with a selected candidate re-applies `filter_live_listings` to any cached listings without triggering a scrape.
- [ ] Integration tests using a fake `LiveListingProvider` verify cache-peek on select, on-demand fetch, single-candidate `force_refresh=True`, criteria filtering, error handling, and `RunLogger` JSONL trace output.
