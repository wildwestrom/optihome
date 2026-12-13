"""Tests for SqliteApiCache.get_entry, normalize_live_listings_key, and CachedLiveListingProvider."""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from optihome.adapters.sqlite_cache import (
    DEFAULT_LIVE_LISTINGS_TTL_SECONDS,
    CachedLiveListingProvider,
    SqliteApiCache,
    normalize_live_listings_key,
)
from optihome.domain import (
    Candidate,
    Deal,
    HousingType,
    LiveListing,
    LiveListingDiagnostics,
    LiveListingFetchResult,
    LiveListingsStatus,
    Precision,
)
from optihome.ports import (
    DiagnosticLiveListingProvider,
    LiveListingError,
    LiveListingLookupResult,
)


def _make_candidate(
    *,
    location_id: int = 101,
    housing_type: HousingType = HousingType.APARTMENT,
    deal: Deal = Deal.JEONSE,
    precision: Precision = Precision.JIBUN,
    address: str = "서울특별시 강남구 역삼동 737",
    building_name: str | None = "역삼 래미안",
    latest_amount_manwon: int = 80_000,
    latest_monthly_rent_manwon: int = 0,
    latest_floor_space: float | None = 84.9,
    lat: float = 37.5001,
    lon: float = 127.0365,
) -> Candidate:
    return Candidate(
        location_id=location_id,
        housing_type=housing_type,
        deal=deal,
        precision=precision,
        transaction_count=3,
        lat=lat,
        lon=lon,
        address=address,
        building_name=building_name,
        latest_amount_manwon=latest_amount_manwon,
        latest_monthly_rent_manwon=latest_monthly_rent_manwon,
        latest_floor_space=latest_floor_space,
        latest_contract_date=date(2026, 1, 15),
    )


def test_sqlite_api_cache_get_entry_returns_payload_and_created_at(tmp_path: Path) -> None:
    cache = SqliteApiCache(tmp_path / "api_cache.sqlite")

    assert cache.get_entry("live_listings", "missing") is None
    assert cache.get("live_listings", "missing") is None

    payload = {"status": "ready", "listings": []}
    cache.set("live_listings", "bldg-1", payload)

    entry = cache.get_entry("live_listings", "bldg-1")
    assert entry is not None
    stored_payload, created_at = entry
    assert stored_payload == payload
    assert isinstance(created_at, str)
    # Must be a valid ISO-8601 timestamp
    parsed = datetime.fromisoformat(created_at)
    assert parsed.tzinfo is not None

    # Existing get() contract remains unchanged
    assert cache.get("live_listings", "bldg-1") == payload


def test_normalize_live_listings_key_is_building_level_and_criteria_independent() -> None:
    base = _make_candidate()
    # Different deal, price, floor space, precision, coordinates -> SAME key
    different_deal_and_metrics = _make_candidate(
        deal=Deal.WOLSE,
        precision=Precision.DONG,
        latest_amount_manwon=5_000,
        latest_monthly_rent_manwon=180,
        latest_floor_space=59.2,
        lat=37.5099,
        lon=127.0401,
    )
    # Whitespace/casing normalization -> SAME key
    whitespace_variant = _make_candidate(
        address="  서울특별시   강남구 역삼동 737 ",
        building_name="  역삼   래미안  ",
    )

    assert normalize_live_listings_key(base) == normalize_live_listings_key(
        different_deal_and_metrics
    )
    assert normalize_live_listings_key(base) == normalize_live_listings_key(whitespace_variant)

    # None and empty building_name normalize identically
    no_name = _make_candidate(building_name=None)
    empty_name = _make_candidate(building_name="   ")
    assert normalize_live_listings_key(no_name) == normalize_live_listings_key(empty_name)

    # Building/location identity changes -> DIFFERENT keys
    assert normalize_live_listings_key(base) != normalize_live_listings_key(
        _make_candidate(location_id=202)
    )
    assert normalize_live_listings_key(base) != normalize_live_listings_key(
        _make_candidate(housing_type=HousingType.OFFICETEL)
    )
    assert normalize_live_listings_key(base) != normalize_live_listings_key(
        _make_candidate(address="서울특별시 서초구 서초동 100")
    )
    assert normalize_live_listings_key(base) != normalize_live_listings_key(
        _make_candidate(building_name="역삼 자이")
    )


def _make_listing(
    article_id: str,
    *,
    deal: Deal = Deal.JEONSE,
    amount_manwon: int = 75_000,
    monthly_rent_manwon: int = 0,
    floor_space_m2: float | None = 84.9,
    complex_id: str | None = "12345",
) -> LiveListing:
    return LiveListing(
        article_id=article_id,
        housing_type=HousingType.APARTMENT,
        deal=deal,
        amount_manwon=amount_manwon,
        monthly_rent_manwon=monthly_rent_manwon,
        floor_space_m2=floor_space_m2,
        floor_info="10/20",
        building_name="역삼 래미안",
        complex_id=complex_id,
        listing_url=f"https://fin.land.naver.com/articles/{article_id}",
        broker_office="래미안공인중개사",
        feature="역세권 남향",
    )


class _CountingListingProvider:
    """Minimal plain LiveListingProvider stub (non-diagnostic)."""

    def __init__(
        self,
        responses: list[LiveListingFetchResult | Exception],
    ) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[Candidate, bool]] = []

    def fetch_listings(
        self,
        candidate: Candidate,
        *,
        force_refresh: bool = False,
    ) -> LiveListingFetchResult:
        self.calls.append((candidate, force_refresh))
        nxt = self._responses.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt

    def get_cached_listings(self, candidate: Candidate) -> LiveListingFetchResult | None:
        raise AssertionError("Inner get_cached_listings should not be called by cache decorator")


def test_cached_live_listing_provider_hit_miss_and_zero_scrape_peek(tmp_path: Path) -> None:
    db_path = tmp_path / "api_cache.sqlite"
    cache = SqliteApiCache(db_path)
    candidate = _make_candidate()
    listings = (
        _make_listing("a-1", deal=Deal.JEONSE, amount_manwon=75_000),
        _make_listing("a-2", deal=Deal.WOLSE, amount_manwon=5_000, monthly_rent_manwon=180),
    )
    inner = _CountingListingProvider(
        [LiveListingFetchResult(status=LiveListingsStatus.READY, listings=listings)]
    )
    provider = CachedLiveListingProvider(inner=inner, cache=cache)

    assert isinstance(provider, DiagnosticLiveListingProvider)
    assert provider.NAMESPACE == "live_listings"

    # Zero-scrape peek on empty cache must not call inner
    assert provider.get_cached_listings(candidate) is None
    assert len(inner.calls) == 0

    # First fetch misses cache and invokes inner once
    first = provider.fetch_listings_with_diagnostics(candidate)
    assert len(inner.calls) == 1
    assert first.result.status is LiveListingsStatus.READY
    assert first.result.listings == listings
    assert first.result.cache_hit is False
    assert first.result.fetched_at is not None
    assert first.diagnostics.cache_hit is False
    assert first.diagnostics.outcome is LiveListingsStatus.READY
    assert first.diagnostics.force_refresh is False
    assert first.diagnostics.total_fetched_count == 2
    assert first.diagnostics.complex_id == "12345"
    assert first.diagnostics.fetched_at == first.result.fetched_at

    # Verify stored entry timestamp matches fetched_at
    key = normalize_live_listings_key(candidate)
    entry = cache.get_entry("live_listings", key)
    assert entry is not None
    _, created_at = entry
    assert first.result.fetched_at == created_at

    # Peek returns cached unfiltered listings with cache_hit=True and fetched_at=created_at
    # without calling inner
    peeked = provider.get_cached_listings(candidate)
    assert peeked is not None
    assert peeked.status is LiveListingsStatus.READY
    assert peeked.listings == listings
    assert peeked.cache_hit is True
    assert peeked.fetched_at == created_at
    assert len(inner.calls) == 1

    # Brand-new provider + SqliteApiCache on same DB file hits cache even when
    # candidate has different deal / price / floor_space (criteria-independent key)
    different_deal_candidate = _make_candidate(
        deal=Deal.SALE,
        latest_amount_manwon=150_000,
        latest_floor_space=59.9,
    )
    inner2 = _CountingListingProvider([])
    provider2 = CachedLiveListingProvider(inner=inner2, cache=SqliteApiCache(db_path))

    second = provider2.fetch_listings_with_diagnostics(different_deal_candidate)
    assert len(inner2.calls) == 0
    assert second.result.status is LiveListingsStatus.READY
    assert second.result.listings == listings
    assert second.result.cache_hit is True
    assert second.result.fetched_at == created_at
    assert second.diagnostics.cache_hit is True
    assert second.diagnostics.force_refresh is False
    assert second.diagnostics.total_fetched_count == 2
    assert second.diagnostics.fetched_at == created_at
    assert second.diagnostics.complex_id == "12345"

    # Plain fetch_listings() returns the same cached result
    plain = provider2.fetch_listings(different_deal_candidate)
    assert plain == second.result
    assert len(inner2.calls) == 0


def test_force_refresh_busts_only_target_building_and_preserves_others(tmp_path: Path) -> None:
    cache = SqliteApiCache(tmp_path / "api_cache.sqlite")
    bldg_a = _make_candidate(location_id=101, building_name="역삼 래미안")
    bldg_b = _make_candidate(
        location_id=202,
        address="서울특별시 서초구 서초동 200",
        building_name="서초 자이",
    )
    a_v1 = (_make_listing("a-v1", amount_manwon=70_000),)
    b_v1 = (_make_listing("b-v1", amount_manwon=90_000, complex_id="99999"),)
    a_v2 = (
        _make_listing("a-v2-1", amount_manwon=68_000),
        _make_listing("a-v2-2", amount_manwon=72_000),
    )

    inner = _CountingListingProvider(
        [
            LiveListingFetchResult(status=LiveListingsStatus.READY, listings=a_v1),
            LiveListingFetchResult(status=LiveListingsStatus.READY, listings=b_v1),
            LiveListingFetchResult(status=LiveListingsStatus.READY, listings=a_v2),
        ]
    )
    provider = CachedLiveListingProvider(inner=inner, cache=cache)

    res_a1 = provider.fetch_listings(bldg_a)
    res_b1 = provider.fetch_listings(bldg_b)
    assert res_a1.listings == a_v1
    assert res_b1.listings == b_v1
    assert len(inner.calls) == 2

    # Bust cache for bldg_a only
    refreshed_a = provider.fetch_listings_with_diagnostics(bldg_a, force_refresh=True)
    assert len(inner.calls) == 3
    assert inner.calls[-1] == (bldg_a, True)
    assert refreshed_a.result.listings == a_v2
    assert refreshed_a.result.cache_hit is False
    assert refreshed_a.diagnostics.cache_hit is False
    assert refreshed_a.diagnostics.force_refresh is True
    assert refreshed_a.diagnostics.total_fetched_count == 2

    # bldg_b must still be a cache hit with its original data and timestamp
    cached_b = provider.fetch_listings_with_diagnostics(bldg_b)
    assert len(inner.calls) == 3
    assert cached_b.result.cache_hit is True
    assert cached_b.result.listings == b_v1
    assert cached_b.result.fetched_at == res_b1.fetched_at

    # Subsequent normal call for bldg_a serves the refreshed listings from cache
    cached_a = provider.fetch_listings(bldg_a)
    assert len(inner.calls) == 3
    assert cached_a.cache_hit is True
    assert cached_a.listings == a_v2
    assert cached_a.fetched_at == refreshed_a.result.fetched_at


def test_errors_are_not_cached_and_preserve_existing_cache_on_failed_refresh(
    tmp_path: Path,
) -> None:
    cache = SqliteApiCache(tmp_path / "api_cache.sqlite")
    candidate = _make_candidate()
    valid = (_make_listing("ok-1"),)
    inner = _CountingListingProvider(
        [
            LiveListingError("temporary scrape timeout"),
            LiveListingFetchResult(status=LiveListingsStatus.READY, listings=valid),
            LiveListingError("refresh failed"),
        ]
    )
    provider = CachedLiveListingProvider(inner=inner, cache=cache)

    # Error on miss does not populate cache
    with pytest.raises(LiveListingError, match="temporary scrape timeout"):
        provider.fetch_listings(candidate)
    assert provider.get_cached_listings(candidate) is None

    # Retry succeeds and populates cache
    ok = provider.fetch_listings(candidate)
    assert ok.listings == valid
    assert ok.cache_hit is False

    # Failed force_refresh raises without clobbering the previous good cache entry
    with pytest.raises(LiveListingError, match="refresh failed"):
        provider.fetch_listings(candidate, force_refresh=True)
    still_cached = provider.get_cached_listings(candidate)
    assert still_cached is not None
    assert still_cached.listings == valid
    assert still_cached.cache_hit is True


def test_empty_ready_and_unavailable_results_are_cached_cleanly(tmp_path: Path) -> None:
    cache = SqliteApiCache(tmp_path / "api_cache.sqlite")
    empty_bldg = _make_candidate(location_id=301, building_name="공실 아파트")
    unmatched_bldg = _make_candidate(
        location_id=302,
        housing_type=HousingType.VILLA,
        building_name=None,
    )

    inner = _CountingListingProvider(
        [
            LiveListingFetchResult(status=LiveListingsStatus.READY, listings=()),
            LiveListingFetchResult(status=LiveListingsStatus.UNAVAILABLE, listings=()),
        ]
    )
    provider = CachedLiveListingProvider(inner=inner, cache=cache)

    empty_first = provider.fetch_listings_with_diagnostics(empty_bldg)
    assert empty_first.result.status is LiveListingsStatus.READY
    assert empty_first.result.listings == ()
    assert empty_first.result.cache_hit is False
    assert empty_first.diagnostics.total_fetched_count == 0

    empty_second = provider.fetch_listings_with_diagnostics(empty_bldg)
    assert empty_second.result.status is LiveListingsStatus.READY
    assert empty_second.result.listings == ()
    assert empty_second.result.cache_hit is True
    assert empty_second.result.fetched_at == empty_first.result.fetched_at

    unavail_first = provider.fetch_listings_with_diagnostics(unmatched_bldg)
    assert unavail_first.result.status is LiveListingsStatus.UNAVAILABLE
    assert unavail_first.result.listings == ()
    assert unavail_first.result.cache_hit is False

    unavail_second = provider.fetch_listings_with_diagnostics(unmatched_bldg)
    assert unavail_second.result.status is LiveListingsStatus.UNAVAILABLE
    assert unavail_second.result.cache_hit is True
    assert len(inner.calls) == 2


@pytest.mark.parametrize(
    "corrupt_payload",
    [
        "not-a-dict",
        {"status": "failed", "listings": []},
        {"status": "ready", "listings": "not-a-list"},
        {"status": "ready", "listings": [{"article_id": "", "housing_type": "apartment"}]},
        {"status": "ready", "listings": [{"article_id": "1", "housing_type": "bogus", "deal": "sale", "amount_manwon": 100}]},
        {"status": "ready", "listings": [{"article_id": "1", "housing_type": "apartment", "deal": "sale", "amount_manwon": 100, "floor_space_m2": float("inf")}]},
        {"status": "ready", "listings": [{"article_id": "1", "housing_type": "apartment", "deal": "sale", "amount_manwon": 100, "floor_space_m2": float("nan")}]},
        {"status": "unavailable", "listings": [{"article_id": "1", "housing_type": "apartment", "deal": "sale", "amount_manwon": 100}]},
    ],
)
def test_corrupt_cached_payloads_are_ignored_and_overwritten(
    tmp_path: Path,
    corrupt_payload: object,
) -> None:
    cache = SqliteApiCache(tmp_path / "api_cache.sqlite")
    candidate = _make_candidate()
    key = normalize_live_listings_key(candidate)
    cache.set("live_listings", key, corrupt_payload)

    fresh_listings = (_make_listing("recovered-1"),)
    inner = _CountingListingProvider(
        [LiveListingFetchResult(status=LiveListingsStatus.READY, listings=fresh_listings)]
    )
    provider = CachedLiveListingProvider(inner=inner, cache=cache)

    assert provider.get_cached_listings(candidate) is None
    assert len(inner.calls) == 0

    fetched = provider.fetch_listings(candidate)
    assert len(inner.calls) == 1
    assert fetched.cache_hit is False
    assert fetched.listings == fresh_listings

    # Now cleanly cached
    assert provider.get_cached_listings(candidate) is not None


def test_corrupt_raw_json_in_sqlite_is_treated_as_cache_miss(tmp_path: Path) -> None:
    db_path = tmp_path / "api_cache.sqlite"
    cache = SqliteApiCache(db_path)
    candidate = _make_candidate()
    key = normalize_live_listings_key(candidate)

    with sqlite3.connect(db_path) as con:
        con.execute(
            "INSERT INTO api_cache (namespace, cache_key, payload_json, created_at) "
            "VALUES (?, ?, ?, ?)",
            ("live_listings", key, "{not valid json", "2026-01-01T00:00:00+00:00"),
        )
        con.commit()

    fresh_listings = (_make_listing("recovered-json"),)
    inner = _CountingListingProvider(
        [LiveListingFetchResult(status=LiveListingsStatus.READY, listings=fresh_listings)]
    )
    provider = CachedLiveListingProvider(inner=inner, cache=cache)

    assert provider.get_cached_listings(candidate) is None
    fetched = provider.fetch_listings(candidate)
    assert fetched.listings == fresh_listings
    assert fetched.cache_hit is False


class _DiagnosticStubProvider:
    """Stub implementing DiagnosticLiveListingProvider."""

    def __init__(self, lookup: LiveListingLookupResult) -> None:
        self._lookup = lookup
        self.calls: int = 0

    def fetch_listings(
        self,
        candidate: Candidate,
        *,
        force_refresh: bool = False,
    ) -> LiveListingFetchResult:
        raise AssertionError("Diagnostic inner should be called via fetch_listings_with_diagnostics")

    def get_cached_listings(self, candidate: Candidate) -> LiveListingFetchResult | None:
        return None

    def fetch_listings_with_diagnostics(
        self,
        candidate: Candidate,
        *,
        force_refresh: bool = False,
    ) -> LiveListingLookupResult:
        self.calls += 1
        return self._lookup


def test_cached_provider_preserves_diagnostic_complex_id_across_cache_hit(tmp_path: Path) -> None:
    cache = SqliteApiCache(tmp_path / "api_cache.sqlite")
    candidate = _make_candidate()
    stub = _DiagnosticStubProvider(
        LiveListingLookupResult(
            result=LiveListingFetchResult(status=LiveListingsStatus.READY, listings=()),
            diagnostics=LiveListingDiagnostics(
                cache_hit=False,
                outcome=LiveListingsStatus.READY,
                complex_id="777888",
                total_fetched_count=0,
            ),
        )
    )
    provider = CachedLiveListingProvider(inner=stub, cache=cache)

    miss = provider.fetch_listings_with_diagnostics(candidate)
    assert stub.calls == 1
    assert miss.diagnostics.complex_id == "777888"
    assert miss.diagnostics.cache_hit is False

    hit = provider.fetch_listings_with_diagnostics(candidate)
    assert stub.calls == 1
    assert hit.diagnostics.complex_id == "777888"
    assert hit.diagnostics.cache_hit is True


def test_cached_live_listing_provider_reuses_within_ttl_and_refetches_after_expiry(
    tmp_path: Path,
) -> None:
    assert DEFAULT_LIVE_LISTINGS_TTL_SECONDS > 0
    cache = SqliteApiCache(tmp_path / "ttl_cache.sqlite")
    candidate = _make_candidate()
    v1 = (_make_listing("ttl-1", amount_manwon=70_000),)
    v2 = (_make_listing("ttl-2", amount_manwon=68_000),)

    now_holder = [datetime.now(UTC)]
    inner = _CountingListingProvider(
        [
            LiveListingFetchResult(status=LiveListingsStatus.READY, listings=v1),
            LiveListingFetchResult(status=LiveListingsStatus.READY, listings=v2),
        ]
    )
    provider = CachedLiveListingProvider(
        inner=inner,
        cache=cache,
        ttl_seconds=300.0,
        now_fn=lambda: now_holder[0],
    )

    first = provider.fetch_listings(candidate)
    assert first.cache_hit is False
    assert first.listings == v1
    assert len(inner.calls) == 1

    # 120 seconds later (within 300s TTL): cache hit with zero scrapes
    now_holder[0] = now_holder[0] + timedelta(seconds=120)
    peek_fresh = provider.get_cached_listings(candidate)
    assert peek_fresh is not None
    assert peek_fresh.listings == v1
    within_ttl = provider.fetch_listings(candidate)
    assert within_ttl.cache_hit is True
    assert within_ttl.listings == v1
    assert len(inner.calls) == 1

    # 301 seconds after creation (beyond 300s TTL): expired -> miss & re-fetch
    now_holder[0] = now_holder[0] + timedelta(seconds=200)
    assert provider.get_cached_listings(candidate) is None
    refreshed = provider.fetch_listings(candidate)
    assert refreshed.cache_hit is False
    assert refreshed.listings == v2
    assert len(inner.calls) == 2

