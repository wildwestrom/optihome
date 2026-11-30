"""Tests for live listing domain models, criteria filtering, ports, and serialization."""

from __future__ import annotations

import json
import math

import pytest

from optihome.domain import (
    Budget,
    Candidate,
    Deal,
    ErrorDiagnostics,
    HousingType,
    LiveListing,
    LiveListingDiagnostics,
    LiveListingFetchResult,
    LiveListingsState,
    LiveListingsStatus,
    Precision,
    SearchCriteria,
    canonical_json,
    filter_live_listings,
    serialize_domain,
)
from optihome.ports import (
    DiagnosticLiveListingProvider,
    LiveListingError,
    LiveListingLookupResult,
    LiveListingProvider,
)


def _listing(
    *,
    article_id: str = "2601234567",
    housing_type: HousingType = HousingType.APARTMENT,
    deal: Deal = Deal.JEONSE,
    amount_manwon: int = 45_000,
    monthly_rent_manwon: int = 0,
    floor_space_m2: float | None = 59.84,
    floor_info: str = "12/25",
    building_name: str | None = "테스트아파트",
    complex_id: str | None = "12345",
    listing_url: str = "https://fin.land.naver.com/articles/2601234567",
    broker_office: str | None = "행복공인중개사",
    feature: str | None = "남향 역세권",
) -> LiveListing:
    return LiveListing(
        article_id=article_id,
        housing_type=housing_type,
        deal=deal,
        amount_manwon=amount_manwon,
        monthly_rent_manwon=monthly_rent_manwon,
        floor_space_m2=floor_space_m2,
        floor_info=floor_info,
        building_name=building_name,
        complex_id=complex_id,
        listing_url=listing_url,
        broker_office=broker_office,
        feature=feature,
    )


def test_live_listing_and_state_invariants() -> None:
    listing = _listing()
    assert listing.article_id == "2601234567"
    assert listing.deal is Deal.JEONSE
    assert listing.floor_space_m2 == 59.84

    # NaN floor_space_m2 is permitted at construction so filtering can exclude it
    nan_listing = _listing(floor_space_m2=math.nan)
    assert nan_listing.floor_space_m2 is not None and math.isnan(nan_listing.floor_space_m2)

    with pytest.raises(ValueError, match="article_id"):
        _listing(article_id="   ")
    with pytest.raises(ValueError, match="amount_manwon"):
        _listing(amount_manwon=-1)
    with pytest.raises(ValueError, match="monthly_rent_manwon"):
        _listing(monthly_rent_manwon=-5)
    with pytest.raises(ValueError, match="floor_space_m2"):
        _listing(floor_space_m2=-10.0)

    # Default LiveListingsState is IDLE
    idle = LiveListingsState()
    assert idle.status is LiveListingsStatus.IDLE
    assert idle.listings == ()
    assert idle.total_cached_count == 0
    assert idle.fetched_at is None
    assert idle.cache_hit is False
    assert idle.error is None

    # Valid READY state with filtered subset
    ready = LiveListingsState(
        status=LiveListingsStatus.READY,
        listings=(listing,),
        total_cached_count=3,
        fetched_at="2026-11-30T10:00:00+00:00",
        cache_hit=True,
    )
    assert ready.total_cached_count == 3
    assert len(ready.listings) == 1

    # Invalid LiveListingsState combinations
    with pytest.raises(ValueError, match="total_cached_count"):
        LiveListingsState(status=LiveListingsStatus.READY, listings=(listing,), total_cached_count=0)
    with pytest.raises(ValueError, match="READY"):
        LiveListingsState(status=LiveListingsStatus.IDLE, listings=(listing,), total_cached_count=1)
    with pytest.raises(ValueError, match="error"):
        LiveListingsState(status=LiveListingsStatus.FAILED)

    # LiveListingFetchResult invariants
    fetch_ok = LiveListingFetchResult(
        status=LiveListingsStatus.READY,
        listings=(listing,),
        fetched_at="2026-11-30T10:00:00+00:00",
        cache_hit=False,
    )
    assert fetch_ok.status is LiveListingsStatus.READY
    assert len(fetch_ok.listings) == 1

    fetch_unavail = LiveListingFetchResult(status=LiveListingsStatus.UNAVAILABLE)
    assert fetch_unavail.listings == ()

    with pytest.raises(ValueError, match="UNAVAILABLE"):
        LiveListingFetchResult(status=LiveListingsStatus.UNAVAILABLE, listings=(listing,))
    with pytest.raises(ValueError, match="READY or UNAVAILABLE"):
        LiveListingFetchResult(status=LiveListingsStatus.FAILED)


def test_filter_live_listings_by_deal_budget_and_floor_space() -> None:
    listings = (
        _listing(article_id="s-ok", deal=Deal.SALE, amount_manwon=80_000, floor_space_m2=84.0),
        _listing(article_id="s-high", deal=Deal.SALE, amount_manwon=80_001, floor_space_m2=84.0),
        _listing(article_id="j-ok", deal=Deal.JEONSE, amount_manwon=40_000, floor_space_m2=59.0),
        _listing(article_id="j-high", deal=Deal.JEONSE, amount_manwon=40_001, floor_space_m2=59.0),
        _listing(
            article_id="w-ok",
            deal=Deal.WOLSE,
            amount_manwon=10_000,
            monthly_rent_manwon=100,
            floor_space_m2=59.0,
        ),
        _listing(
            article_id="w-dep-high",
            deal=Deal.WOLSE,
            amount_manwon=40_001,
            monthly_rent_manwon=80,
            floor_space_m2=59.0,
        ),
        _listing(
            article_id="w-rent-high",
            deal=Deal.WOLSE,
            amount_manwon=10_000,
            monthly_rent_manwon=101,
            floor_space_m2=59.0,
        ),
    )

    capped_criteria = SearchCriteria(
        commute_constraints=(),
        budget=Budget(max_sale=80_000, max_deposit=40_000, max_monthly_rent=100),
        deals=None,
        min_floor_space=None,
    )
    matched = filter_live_listings(listings, criteria=capped_criteria)
    assert isinstance(matched, tuple)
    assert [item.article_id for item in matched] == ["s-ok", "j-ok", "w-ok"]

    # Specific deals subset
    lease_only = SearchCriteria(
        commute_constraints=(),
        budget=Budget(max_sale=80_000, max_deposit=40_000, max_monthly_rent=100),
        deals=(Deal.JEONSE, Deal.WOLSE),
    )
    assert [item.article_id for item in filter_live_listings(listings, criteria=lease_only)] == [
        "j-ok",
        "w-ok",
    ]

    # Empty deals tuple matches none (mirrors Candidate.from_transactions)
    empty_deals = SearchCriteria(
        commute_constraints=(),
        budget=Budget(),
        deals=(),
    )
    assert filter_live_listings(listings, criteria=empty_deals) == ()

    # Rent-only cap leaves deposit unbounded for wolse
    rent_only = SearchCriteria(
        commute_constraints=(),
        budget=Budget(max_monthly_rent=100),
        deals=(Deal.WOLSE,),
    )
    assert [item.article_id for item in filter_live_listings(listings, criteria=rent_only)] == [
        "w-ok",
        "w-dep-high",
    ]


def test_filter_live_listings_min_floor_space_excludes_missing_and_nan() -> None:
    listings = (
        _listing(article_id="none", floor_space_m2=None),
        _listing(article_id="nan", floor_space_m2=math.nan),
        _listing(article_id="small", floor_space_m2=58.9),
        _listing(article_id="exact", floor_space_m2=59.0),
        _listing(article_id="large", floor_space_m2=84.9),
    )

    unbounded = SearchCriteria(commute_constraints=(), budget=Budget(), min_floor_space=None)
    assert [item.article_id for item in filter_live_listings(listings, criteria=unbounded)] == [
        "none",
        "nan",
        "small",
        "exact",
        "large",
    ]

    min_59 = SearchCriteria(commute_constraints=(), budget=Budget(), min_floor_space=59.0)
    assert [item.article_id for item in filter_live_listings(listings, criteria=min_59)] == [
        "exact",
        "large",
    ]


def test_live_listing_port_protocols_and_error_diagnostics() -> None:
    candidate = Candidate(
        location_id=42,
        housing_type=HousingType.APARTMENT,
        deal=Deal.JEONSE,
        precision=Precision.ROAD_ADDR,
        transaction_count=2,
        lat=37.5,
        lon=127.0,
        address="서울특별시 강남구 테헤란로 152",
        building_name="테스트아파트",
    )

    class _FakeProvider:
        def __init__(self) -> None:
            self.cached: LiveListingFetchResult | None = None

        def fetch_listings(
            self,
            cand: Candidate,
            *,
            force_refresh: bool = False,
        ) -> LiveListingFetchResult:
            return self.fetch_listings_with_diagnostics(
                cand, force_refresh=force_refresh
            ).result

        def fetch_listings_with_diagnostics(
            self,
            cand: Candidate,
            *,
            force_refresh: bool = False,
        ) -> LiveListingLookupResult:
            res = LiveListingFetchResult(
                status=LiveListingsStatus.READY,
                listings=(_listing(),),
                fetched_at="2026-11-30T10:00:00+00:00",
                cache_hit=not force_refresh and self.cached is not None,
            )
            self.cached = res
            diag = LiveListingDiagnostics(
                cache_hit=res.cache_hit,
                outcome=res.status,
                force_refresh=force_refresh,
                total_fetched_count=len(res.listings),
                complex_id="12345",
                fetched_at=res.fetched_at,
                duration_ms=12.5,
                candidate_key=(cand.location_id, cand.housing_type, cand.deal),
            )
            return LiveListingLookupResult(result=res, diagnostics=diag)

        def get_cached_listings(self, cand: Candidate) -> LiveListingFetchResult | None:
            _ = cand
            return self.cached

    provider: LiveListingProvider = _FakeProvider()
    assert isinstance(provider, DiagnosticLiveListingProvider)
    assert provider.get_cached_listings(candidate) is None

    lookup = provider.fetch_listings_with_diagnostics(candidate, force_refresh=True)
    assert lookup.result.status is LiveListingsStatus.READY
    assert lookup.diagnostics.force_refresh is True
    assert lookup.diagnostics.total_fetched_count == 1
    assert provider.get_cached_listings(candidate) == lookup.result

    err_diag = LiveListingDiagnostics(
        cache_hit=False,
        outcome=LiveListingsStatus.FAILED,
        force_refresh=True,
    )
    err = LiveListingError("browser launch failed", diagnostics=err_diag)
    assert str(err) == "browser launch failed"
    assert err.diagnostics == err_diag


def test_canonical_serialization_of_live_listing_types() -> None:
    listing = _listing(
        article_id="2609999999",
        deal=Deal.WOLSE,
        amount_manwon=5_000,
        monthly_rent_manwon=95,
        floor_space_m2=59.84,
    )
    assert serialize_domain(listing) == {
        "article_id": "2609999999",
        "housing_type": "apartment",
        "deal": "wolse",
        "amount_manwon": 5_000,
        "monthly_rent_manwon": 95,
        "floor_space_m2": 59.84,
        "floor_info": "12/25",
        "building_name": "테스트아파트",
        "complex_id": "12345",
        "listing_url": "https://fin.land.naver.com/articles/2601234567",
        "broker_office": "행복공인중개사",
        "feature": "남향 역세권",
    }

    # NaN floor_space_m2 serializes safely as None; inf is rejected
    nan_serialized = serialize_domain(_listing(floor_space_m2=math.nan))
    assert nan_serialized["floor_space_m2"] is None
    with pytest.raises(ValueError, match="non-finite"):
        serialize_domain(_listing(floor_space_m2=math.inf))

    fetch_result = LiveListingFetchResult(
        status=LiveListingsStatus.READY,
        listings=(listing,),
        fetched_at="2026-11-30T10:00:00+00:00",
        cache_hit=True,
    )
    assert serialize_domain(fetch_result) == {
        "status": "ready",
        "listings": [serialize_domain(listing)],
        "fetched_at": "2026-11-30T10:00:00+00:00",
        "cache_hit": True,
    }

    state = LiveListingsState(
        status=LiveListingsStatus.READY,
        listings=(listing,),
        total_cached_count=4,
        fetched_at="2026-11-30T10:00:00+00:00",
        cache_hit=True,
        error=None,
    )
    assert serialize_domain(state) == {
        "status": "ready",
        "listings": [serialize_domain(listing)],
        "total_cached_count": 4,
        "fetched_at": "2026-11-30T10:00:00+00:00",
        "cache_hit": True,
        "error": None,
    }

    err_diag = ErrorDiagnostics(
        error_type="LiveListingError",
        error_module="optihome.ports.listings",
        message="timeout",
        traceback="Traceback...",
    )
    diagnostics = LiveListingDiagnostics(
        cache_hit=False,
        outcome=LiveListingsStatus.FAILED,
        force_refresh=True,
        total_fetched_count=0,
        matched_count=None,
        complex_id="12345",
        fetched_at=None,
        duration_ms=123.4567,
        error=err_diag,
        run_id="run-1",
        step_number=2,
        candidate_key=(42, HousingType.APARTMENT, Deal.JEONSE),
    )
    serialized_diag = serialize_domain(diagnostics)
    assert serialized_diag == {
        "cache_hit": False,
        "outcome": "failed",
        "force_refresh": True,
        "total_fetched_count": 0,
        "matched_count": None,
        "complex_id": "12345",
        "fetched_at": None,
        "duration_ms": 123.457,
        "error": serialize_domain(err_diag),
        "run_id": "run-1",
        "step_number": 2,
        "candidate_key": [42, "apartment", "jeonse"],
    }
    assert json.loads(canonical_json(diagnostics)) == serialized_diag
    assert json.loads(canonical_json(state)) == serialize_domain(state)



