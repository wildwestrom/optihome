# 02: Persistent Building-Level Listing Cache with Single-Candidate Cache Bust

**What to build:** Extend `SqliteApiCache` to expose stored `created_at` timestamps and add `CachedLiveListingProvider` in `src/optihome/adapters/sqlite_cache.py`. The cache must store *all* active listings scraped for a building/location (unfiltered by budget, deal, or floor space) under a deterministic building-level key, support zero-scrape cache peeks, and allow busting the cache for a single candidate at a time via `force_refresh=True`.

**Blocked by:** 01 (Domain Models, Criteria Filtering, and LiveListingProvider Port)

**Status:** ready-for-agent

- [ ] `SqliteApiCache` provides `get_entry(namespace, cache_key)` returning `(payload, created_at)` (or `None` on miss) without breaking existing `get()`/`set()` callers.
- [ ] `normalize_live_listings_key(candidate)` keys on building/location identity (`location_id`, `housing_type`, normalized `address`, normalized `building_name`) — intentionally *excluding* `deal`, `budget`, and `min_floor_space` so criteria changes reuse the cached scrape.
- [ ] `CachedLiveListingProvider` (namespace `"live_listings"`):
  - Returns cached unfiltered listings with `cache_hit=True` and `fetched_at=created_at` on normal calls (`force_refresh=False`).
  - Only invokes the inner scraper on a cache miss or when `force_refresh=True`, overwriting only that building's cache entry on success.
  - Exposes `get_cached_listings(candidate)` to read cached listings without ever invoking the inner scraper.
  - Does not cache `FAILED` errors (or corrupt payloads), while cleanly handling empty/zero-listing valid scrape results.
- [ ] Unit tests verify cache hit/miss, criteria-independence of the cache key, single-candidate `force_refresh=True` invalidation without affecting other cached buildings, and `get_cached_listings` never calling the inner provider.
