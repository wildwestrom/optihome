"""Tests for multi-POI SearchService orchestration without live network calls."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from shapely.geometry import Point, shape

from optihome.adapters import CachedLiveListingProvider, SqliteApiCache
from optihome.app.search import DestinationNotFoundError, SearchService
from optihome.domain import (
    LIVE_SCAN_CAP,
    Budget,
    Candidate,
    CommuteConstraint,
    Deal,
    GeocodedLocation,
    GeoPoint,
    HousingType,
    LiveListing,
    LiveListingFetchResult,
    LiveListingsStatus,
    Precision,
    Priority,
    SearchCriteria,
    SearchOutcome,
    SortCriterion,
    Transaction,
    TransportMode,
    candidate_key,
)
from optihome.ports import LiveListingError, TravelTimeError


def _rect(min_lon: float, min_lat: float, max_lon: float, max_lat: float) -> dict[str, Any]:
    return {
        "type": "Polygon",
        "coordinates": [
            [
                [min_lon, min_lat],
                [max_lon, min_lat],
                [max_lon, max_lat],
                [min_lon, max_lat],
                [min_lon, min_lat],
            ]
        ],
    }


class _StubGeocoder:
    def __init__(self, locations: Mapping[str, GeocodedLocation | None]) -> None:
        self._locations = dict(locations)

    def geocode(self, query: str) -> GeocodedLocation | None:
        return self._locations.get(query)


class _StubIsochroneProvider:
    def __init__(self, polygons_by_point: Mapping[tuple[float, float], dict[str, Any]]) -> None:
        self._polygons = dict(polygons_by_point)

    def get_isochrone(
        self,
        point: GeoPoint,
        max_travel_minutes: int,
        transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT,
    ) -> dict[str, Any]:
        return self._polygons[(point.lat, point.lon)]


class _SpatialStubHousingRepo:
    """In-memory repository stub that filters transactions by the queried GeoJSON polygon."""

    def __init__(self, transactions: Sequence[Transaction], *, forbid_calls: bool = False) -> None:
        self._transactions = list(transactions)
        self._forbid_calls = forbid_calls
        self.queried_areas: list[Mapping[str, Any]] = []

    def query_transactions_in_area(
        self,
        area_geojson: Mapping[str, Any],
        *,
        housing_types: Sequence[HousingType] | None = None,
        deals: Sequence[Deal] | None = None,
    ) -> list[Transaction]:
        if self._forbid_calls:
            raise AssertionError("query_transactions_in_area must not be called for empty area")
        self.queried_areas.append(area_geojson)
        area = shape(area_geojson)
        return [tx for tx in self._transactions if area.covers(Point(tx.lon, tx.lat))]


def _sample_tx(
    location_id: int,
    *,
    lon: float = 127.03,
    lat: float = 37.50,
    amount: int = 30_000,
) -> Transaction:
    return Transaction(
        housing_type=HousingType.APARTMENT,
        deal=Deal.JEONSE,
        amount_manwon=amount,
        monthly_rent_manwon=0,
        floor_space=59.0,
        location_id=location_id,
        precision=Precision.JIBUN,
        lat=lat,
        lon=lon,
        sigungu="서울특별시 강남구 역삼동",
        jibun=str(location_id),
        road=f"테헤란로 {location_id}",
        building_name=f"아파트{location_id}",
        contract_date="2026-10-15",
    )


def test_single_required_constraint_search_returns_candidates_and_outcome() -> None:
    dest = GeocodedLocation(
        query="서울특별시 강남구 테헤란로 152",
        lat=37.50,
        lon=127.03,
        road_address="서울특별시 강남구 테헤란로 152",
    )
    iso = _rect(127.00, 37.49, 127.06, 37.53)
    txs = [
        _sample_tx(1, lon=127.02, lat=37.50, amount=25_000),
        _sample_tx(1, lon=127.02, lat=37.50, amount=28_000),  # duplicate key -> merged
        _sample_tx(2, lon=127.03, lat=37.51, amount=30_000),
        _sample_tx(3, lon=127.04, lat=37.52, amount=35_000),
        _sample_tx(4, lon=127.04, lat=37.52, amount=90_000),  # over budget -> excluded
    ]
    service = SearchService(
        geocoder=_StubGeocoder({dest.query: dest}),
        isochrone_provider=_StubIsochroneProvider({(dest.lat, dest.lon): iso}),
        housing_repo=_SpatialStubHousingRepo(txs),
    )

    result = service.search(
        SearchCriteria(
            commute_constraints=(
                CommuteConstraint(
                    label="Work",
                    destination_query=dest.query,
                    max_travel_minutes=30,
                    priority=Priority.REQUIRED,
                ),
            ),
            budget=Budget(max_deposit=40_000),
        )
    )

    assert len(result.resolved_constraints) == 1
    assert result.resolved_constraints[0].destination == dest
    assert result.required_intersection_geojson is not None
    assert len(result.candidates) == 3
    assert result.total_matching_transactions == 4
    assert result.outcome is SearchOutcome.TARGET_REACHED


def test_multiple_required_constraints_intersect_before_querying_housing_repo() -> None:
    work = GeocodedLocation(query="Work Addr", lat=37.51, lon=127.02, road_address="Work Road")
    school = GeocodedLocation(query="School Addr", lat=37.55, lon=127.06, road_address="School Road")

    # Overlap is lon [127.03, 127.05], lat [37.52, 37.54]
    work_iso = _rect(127.00, 37.50, 127.05, 37.54)
    school_iso = _rect(127.03, 37.52, 127.08, 37.56)

    txs = [
        _sample_tx(1, lon=127.01, lat=37.51),  # work only -> excluded
        _sample_tx(2, lon=127.07, lat=37.55),  # school only -> excluded
        _sample_tx(3, lon=127.04, lat=37.53),  # inside intersection -> included
        _sample_tx(4, lon=127.035, lat=37.525),  # inside intersection -> included
        _sample_tx(5, lon=127.045, lat=37.535),  # inside intersection -> included
    ]
    repo = _SpatialStubHousingRepo(txs)
    service = SearchService(
        geocoder=_StubGeocoder({"Work Addr": work, "School Addr": school}),
        isochrone_provider=_StubIsochroneProvider(
            {(work.lat, work.lon): work_iso, (school.lat, school.lon): school_iso}
        ),
        housing_repo=repo,
    )

    result = service.search(
        SearchCriteria(
            commute_constraints=(
                CommuteConstraint(
                    label="Work",
                    destination_query="Work Addr",
                    max_travel_minutes=30,
                    priority=Priority.REQUIRED,
                ),
                CommuteConstraint(
                    label="School",
                    destination_query="School Addr",
                    max_travel_minutes=25,
                    priority=Priority.REQUIRED,
                ),
            ),
            budget=Budget(max_deposit=40_000),
        )
    )

    assert len(repo.queried_areas) == 1
    assert shape(repo.queried_areas[0]).bounds == (127.03, 37.52, 127.05, 37.54)
    assert result.required_intersection_geojson == repo.queried_areas[0]
    assert {c.location_id for c in result.candidates} == {3, 4, 5}
    assert result.outcome is SearchOutcome.TARGET_REACHED


def test_empty_required_intersection_returns_zero_candidates_too_few_without_querying_repo() -> None:
    west = GeocodedLocation(query="West", lat=37.52, lon=126.85)
    east = GeocodedLocation(query="East", lat=37.52, lon=127.15)
    west_iso = _rect(126.80, 37.50, 126.90, 37.55)
    east_iso = _rect(127.10, 37.50, 127.20, 37.55)

    repo = _SpatialStubHousingRepo([], forbid_calls=True)
    service = SearchService(
        geocoder=_StubGeocoder({"West": west, "East": east}),
        isochrone_provider=_StubIsochroneProvider(
            {(west.lat, west.lon): west_iso, (east.lat, east.lon): east_iso}
        ),
        housing_repo=repo,
    )

    result = service.search(
        SearchCriteria(
            commute_constraints=(
                CommuteConstraint(
                    label="West Office",
                    destination_query="West",
                    max_travel_minutes=20,
                    priority=Priority.REQUIRED,
                ),
                CommuteConstraint(
                    label="East Office",
                    destination_query="East",
                    max_travel_minutes=20,
                    priority=Priority.REQUIRED,
                ),
            ),
            budget=Budget(),
        )
    )

    assert result.required_intersection_geojson is None
    assert result.preferred_overlap_geojson is None
    assert result.candidates == []
    assert result.total_matching_transactions == 0
    assert result.outcome is SearchOutcome.TOO_FEW
    assert len(result.resolved_constraints) == 2


def test_preferred_constraint_never_filters_and_improves_ranking() -> None:
    work = GeocodedLocation(query="Work", lat=37.52, lon=127.03)
    gym = GeocodedLocation(query="Gym", lat=37.535, lon=127.045)
    far = GeocodedLocation(query="Far", lat=35.10, lon=129.00)

    work_iso = _rect(127.00, 37.50, 127.06, 37.55)
    gym_iso = _rect(127.04, 37.53, 127.06, 37.55)
    far_iso = _rect(128.90, 35.00, 129.10, 35.20)

    txs = [
        _sample_tx(1, lon=127.01, lat=37.51),  # outside gym
        _sample_tx(2, lon=127.02, lat=37.52),  # outside gym
        _sample_tx(3, lon=127.05, lat=37.54),  # inside gym
    ]
    repo = _SpatialStubHousingRepo(txs)
    service = SearchService(
        geocoder=_StubGeocoder({"Work": work, "Gym": gym, "Far": far}),
        isochrone_provider=_StubIsochroneProvider(
            {
                (work.lat, work.lon): work_iso,
                (gym.lat, gym.lon): gym_iso,
                (far.lat, far.lon): far_iso,
            }
        ),
        housing_repo=repo,
    )

    req_work = CommuteConstraint(
        label="Work",
        destination_query="Work",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    pref_gym = CommuteConstraint(
        label="Gym",
        destination_query="Gym",
        max_travel_minutes=15,
        priority=Priority.PREFERRED,
    )
    pref_far = CommuteConstraint(
        label="Far Beach",
        destination_query="Far",
        max_travel_minutes=15,
        priority=Priority.PREFERRED,
    )

    baseline = service.search(SearchCriteria(commute_constraints=(req_work,), budget=Budget()))
    with_gym = service.search(
        SearchCriteria(commute_constraints=(req_work, pref_gym), budget=Budget())
    )
    with_disjoint_pref = service.search(
        SearchCriteria(commute_constraints=(req_work, pref_far), budget=Budget())
    )

    baseline_ids = {c.location_id for c in baseline.candidates}
    assert {c.location_id for c in with_gym.candidates} == baseline_ids == {1, 2, 3}
    assert {c.location_id for c in with_disjoint_pref.candidates} == baseline_ids
    # Candidate 3 satisfies Gym and must move to rank #1
    assert with_gym.candidates[0].location_id == 3
    assert with_gym.candidates[0].matched_preferred == ("Gym",)
    assert with_gym.candidates[1].matched_preferred == ()

    # Overlap polygon is populated strictly for visualization, never for candidate filtering
    assert baseline.preferred_overlap_geojson is None
    assert with_gym.preferred_overlap_geojson is not None
    assert shape(with_gym.preferred_overlap_geojson).bounds == pytest.approx(
        (127.04, 37.53, 127.06, 37.55)
    )
    assert with_disjoint_pref.preferred_overlap_geojson is None
    # Every search queried the housing repository using only the required isochrone area
    assert all(
        shape(area).bounds == pytest.approx((127.00, 37.50, 127.06, 37.55))
        for area in repo.queried_areas
    )


def test_search_raises_when_destination_not_found() -> None:
    service = SearchService(
        geocoder=_StubGeocoder({}),
        isochrone_provider=_StubIsochroneProvider({}),
        housing_repo=_SpatialStubHousingRepo([]),
    )

    with pytest.raises(DestinationNotFoundError):
        service.search(
            SearchCriteria(
                commute_constraints=(
                    CommuteConstraint(
                        label="Work",
                        destination_query="존재하지않는주소",
                        max_travel_minutes=30,
                    ),
                ),
                budget=Budget(),
            )
        )


def test_search_raises_when_no_required_constraints_provided() -> None:
    service = SearchService(
        geocoder=_StubGeocoder({}),
        isochrone_provider=_StubIsochroneProvider({}),
        housing_repo=_SpatialStubHousingRepo([]),
    )

    with pytest.raises(ValueError, match="required"):
        service.search(
            SearchCriteria(
                commute_constraints=(
                    CommuteConstraint(
                        label="Gym",
                        destination_query="Some Gym",
                        max_travel_minutes=15,
                        priority=Priority.PREFERRED,
                    ),
                ),
                budget=Budget(),
            )
        )


class _StubTravelTimeProvider:
    def __init__(
        self,
        durations_by_dest: Mapping[tuple[float, float], Mapping[int, int | None]] | None = None,
        *,
        error: Exception | None = None,
    ) -> None:
        self._durations = {
            k: dict(v) for k, v in (durations_by_dest or {}).items()
        }
        self._error = error
        self.calls: int = 0

    def get_travel_minutes(
        self,
        *,
        origins: Mapping[int, GeoPoint],
        destination: GeoPoint,
        max_travel_minutes: int,
        transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT,
    ) -> dict[int, int | None]:
        self.calls += 1
        if self._error is not None:
            raise self._error
        mapping = self._durations.get((destination.lat, destination.lon), {})
        return {loc_id: mapping.get(loc_id) for loc_id in origins}


def test_search_service_shortest_commute_uses_travel_time_provider_and_re_sorts_without_requery() -> (
    None
):
    dest = GeocodedLocation(query="Work", lat=37.50, lon=127.03, road_address="Work Road")
    iso = _rect(127.00, 37.49, 127.06, 37.53)
    txs = [
        _sample_tx(1, lon=127.01, lat=37.50, amount=40_000),
        _sample_tx(2, lon=127.02, lat=37.50, amount=20_000),
        _sample_tx(3, lon=127.03, lat=37.50, amount=30_000),
        _sample_tx(4, lon=127.04, lat=37.50, amount=10_000),
    ]
    repo = _SpatialStubHousingRepo(txs)
    tt_provider = _StubTravelTimeProvider(
        {(dest.lat, dest.lon): {1: 25, 2: 12, 3: None, 4: 18}}
    )
    service = SearchService(
        geocoder=_StubGeocoder({"Work": dest}),
        isochrone_provider=_StubIsochroneProvider({(dest.lat, dest.lon): iso}),
        housing_repo=repo,
        travel_time_provider=tt_provider,
    )
    work = CommuteConstraint(
        label="직장",
        destination_query="Work",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    criteria = SearchCriteria(
        commute_constraints=(work,),
        budget=Budget(),
        sort_criterion=SortCriterion.shortest_commute(),
    )

    res = service.search(criteria)
    # Ordered by TravelTime minutes asc (12, 18, 25), unreachable (None) strictly last
    assert [c.location_id for c in res.candidates] == [2, 4, 1, 3]
    assert res.commute_minutes_estimated is False
    assert res.candidates[0].commute_minutes == (("직장", 12),)
    assert res.candidates[3].commute_minutes == ()
    assert len(repo.queried_areas) == 1

    # Re-sorting to lowestPrice re-orders without querying housing_repo again
    price_res = service.re_sort_result(
        res,
        SearchCriteria(
            commute_constraints=(work,),
            budget=Budget(),
            sort_criterion=SortCriterion.lowest_price(),
        ),
    )
    assert [c.location_id for c in price_res.candidates] == [4, 2, 3, 1]
    assert len(repo.queried_areas) == 1


def test_search_service_shortest_commute_falls_back_to_straight_line_when_api_unavailable() -> None:
    dest = GeocodedLocation(query="Work", lat=37.50, lon=127.00)
    iso = _rect(126.99, 37.49, 127.20, 37.60)
    txs = [
        _sample_tx(1, lon=127.15, lat=37.58),  # farthest
        _sample_tx(2, lon=127.005, lat=37.502),  # closest
        _sample_tx(3, lon=127.05, lat=37.53),  # middle
    ]
    service = SearchService(
        geocoder=_StubGeocoder({"Work": dest}),
        isochrone_provider=_StubIsochroneProvider({(dest.lat, dest.lon): iso}),
        housing_repo=_SpatialStubHousingRepo(txs),
        travel_time_provider=_StubTravelTimeProvider(error=TravelTimeError("API unavailable")),
    )
    work = CommuteConstraint(
        label="직장",
        destination_query="Work",
        max_travel_minutes=60,
        priority=Priority.REQUIRED,
    )

    res = service.search(
        SearchCriteria(
            commute_constraints=(work,),
            budget=Budget(),
            sort_criterion=SortCriterion.shortest_commute(),
        )
    )
    assert res.commute_minutes_estimated is True
    assert [c.location_id for c in res.candidates] == [2, 3, 1]
    assert all(c.commute_minutes_for("직장") is not None for c in res.candidates)


class _StubLiveListingProvider:
    def __init__(
        self,
        responses: Mapping[int, LiveListingFetchResult | Exception],
    ) -> None:
        self._responses = dict(responses)
        self.calls: list[int] = []

    def get_cached_listings(self, candidate: Candidate) -> LiveListingFetchResult | None:
        del candidate
        return None

    def fetch_listings(
        self,
        candidate: Candidate,
        *,
        force_refresh: bool = False,
    ) -> LiveListingFetchResult:
        del force_refresh
        self.calls.append(candidate.location_id)
        outcome = self._responses.get(candidate.location_id)
        if isinstance(outcome, Exception):
            raise outcome
        if outcome is None:
            return LiveListingFetchResult(status=LiveListingsStatus.UNAVAILABLE)
        return outcome


def _live_result(
    article_id: str,
    *,
    amount_manwon: int = 28_000,
    deal: Deal = Deal.JEONSE,
    floor_space_m2: float = 59.5,
) -> LiveListingFetchResult:
    return LiveListingFetchResult(
        status=LiveListingsStatus.READY,
        listings=(
            LiveListing(
                article_id=article_id,
                housing_type=HousingType.APARTMENT,
                deal=deal,
                amount_manwon=amount_manwon,
                floor_space_m2=floor_space_m2,
                floor_info="9/15층",
                listing_url=f"https://fin.land.naver.com/articles/{article_id}",
            ),
        ),
        fetched_at="2026-12-13T08:00:00+00:00",
    )


def test_search_service_verifies_live_listings_drops_empty_keeps_unverified_and_classifies_pool() -> (
    None
):
    dest = GeocodedLocation(query="Work", lat=37.50, lon=127.03)
    iso = _rect(127.00, 37.49, 127.06, 37.53)
    # 16 candidates in ranked order 1..16 (equal preferred & tx_count=1 -> preserve input order)
    txs = [_sample_tx(i, lon=127.02, lat=37.50, amount=30_000) for i in range(1, 17)]
    responses: dict[int, LiveListingFetchResult | Exception] = {
        1: LiveListingFetchResult(status=LiveListingsStatus.UNAVAILABLE),  # dropped
        2: _live_result("a-2", amount_manwon=29_000),  # verified #1
        3: _live_result("a-3-over", amount_manwon=90_000),  # filtered out -> noListings -> dropped
        4: LiveListingError("Naver timeout"),  # unverified (lookupFailed)
        5: _live_result("a-5", amount_manwon=27_000),  # verified #2
        6: _live_result("a-6", amount_manwon=25_000),  # verified #3
        7: _live_result("a-7", amount_manwon=25_000),  # verified #4
        8: _live_result("a-8", amount_manwon=25_000),  # verified #5
        9: _live_result("a-9", amount_manwon=25_000),  # verified #6
        10: _live_result("a-10", amount_manwon=25_000),  # verified #7
        11: _live_result("a-11", amount_manwon=25_000),  # verified #8
        12: _live_result("a-12", amount_manwon=25_000),  # verified #9
        13: _live_result("a-13", amount_manwon=25_000),  # verified #10 -> stops!
        14: _live_result("a-14", amount_manwon=20_000),  # must NOT be scanned
    }
    provider = _StubLiveListingProvider(responses)
    service = SearchService(
        geocoder=_StubGeocoder({"Work": dest}),
        isochrone_provider=_StubIsochroneProvider({(dest.lat, dest.lon): iso}),
        housing_repo=_SpatialStubHousingRepo(txs),
        live_listing_provider=provider,
    )

    res = service.search(
        SearchCriteria(
            commute_constraints=(
                CommuteConstraint(
                    label="Work",
                    destination_query="Work",
                    max_travel_minutes=30,
                    priority=Priority.REQUIRED,
                ),
            ),
            budget=Budget(max_deposit=40_000),
            deals=(Deal.JEONSE,),
        )
    )

    assert provider.calls == list(range(1, 14))
    assert res.live_verification is not None
    assert [c.location_id for c in res.live_verification.verified] == [
        2,
        5,
        6,
        7,
        8,
        9,
        10,
        11,
        12,
        13,
    ]
    assert [c.location_id for c in res.live_verification.unverified] == [4]
    assert [c.location_id for c in res.live_verification.unchecked] == [14, 15, 16]
    assert res.live_verification.scanned_count == 13
    # Remaining pool = 10 verified + 1 unverified + 3 unchecked = 14 > 10 -> TOO_MANY
    assert [c.location_id for c in res.candidates] == [
        2,
        5,
        6,
        7,
        8,
        9,
        10,
        11,
        12,
        13,
        4,
        14,
        15,
        16,
    ]
    assert res.outcome is SearchOutcome.TOO_MANY

    # Pre-loaded live listings stored for verified candidates and FAILED state for unverified
    k2 = candidate_key(res.live_verification.verified[0])
    k4 = candidate_key(res.live_verification.unverified[0])
    assert res.live_listings_by_candidate[k2].status is LiveListingsStatus.READY
    assert [item.article_id for item in res.live_listings_by_candidate[k2].listings] == ["a-2"]
    assert res.live_listings_by_candidate[k4].status is LiveListingsStatus.FAILED
    assert "Naver timeout" in (res.live_listings_by_candidate[k4].error or "")


def test_search_service_live_verification_shortfall_returns_too_few_at_scan_cap() -> None:
    dest = GeocodedLocation(query="Work", lat=37.50, lon=127.03)
    iso = _rect(127.00, 37.49, 127.06, 37.53)
    txs = [_sample_tx(i, lon=127.02, lat=37.50, amount=30_000) for i in range(1, 56)]
    responses: dict[int, LiveListingFetchResult | Exception] = {
        1: _live_result("a-1"),
        2: LiveListingError("HTTP 429"),
        3: LiveListingError("HTTP 429"),
        4: LiveListingError("HTTP 429"),
        5: _live_result("a-5"),
        # 6..50 default to UNAVAILABLE (noListings)
        51: _live_result("a-51"),  # beyond scan cap 50
    }
    provider = _StubLiveListingProvider(responses)
    service = SearchService(
        geocoder=_StubGeocoder({"Work": dest}),
        isochrone_provider=_StubIsochroneProvider({(dest.lat, dest.lon): iso}),
        housing_repo=_SpatialStubHousingRepo(txs),
        live_listing_provider=provider,
    )

    res = service.search(
        SearchCriteria(
            commute_constraints=(
                CommuteConstraint(
                    label="Work",
                    destination_query="Work",
                    max_travel_minutes=30,
                    priority=Priority.REQUIRED,
                ),
            ),
            budget=Budget(max_deposit=40_000),
        )
    )

    assert len(provider.calls) == LIVE_SCAN_CAP
    assert res.live_verification is not None
    assert [c.location_id for c in res.live_verification.verified] == [1, 5]
    assert [c.location_id for c in res.live_verification.unverified] == [2, 3, 4]
    assert [c.location_id for c in res.live_verification.unchecked] == [51, 52, 53, 54, 55]
    # Even though 2 + 3 + 5 = 10 candidates remain, verified < 3 -> TOO_FEW
    assert len(res.candidates) == 10
    assert res.outcome is SearchOutcome.TOO_FEW


def test_search_service_reuses_sqlite_cache_on_relaxation_and_resort_without_banning(
    tmp_path: Path,
) -> None:
    dest = GeocodedLocation(query="Work", lat=37.50, lon=127.03)
    iso = _rect(127.00, 37.49, 127.06, 37.53)
    txs = [
        _sample_tx(1, lon=127.02, lat=37.50, amount=30_000),
        _sample_tx(2, lon=127.02, lat=37.50, amount=28_000),
        _sample_tx(3, lon=127.02, lat=37.50, amount=25_000),
        _sample_tx(4, lon=127.02, lat=37.50, amount=20_000),
    ]
    inner = _StubLiveListingProvider(
        {
            # Loc 1 has a live listing at 45,000만원 (above 35,000 initially, matches 50,000 later!)
            1: _live_result("a-1-45k", amount_manwon=45_000),
            2: _live_result("a-2", amount_manwon=28_000),
            3: _live_result("a-3", amount_manwon=25_000),
            4: _live_result("a-4", amount_manwon=20_000),
        }
    )
    cached_provider = CachedLiveListingProvider(
        inner=inner,
        cache=SqliteApiCache(tmp_path / "search_live_cache.sqlite"),
    )
    service = SearchService(
        geocoder=_StubGeocoder({"Work": dest}),
        isochrone_provider=_StubIsochroneProvider({(dest.lat, dest.lon): iso}),
        housing_repo=_SpatialStubHousingRepo(txs),
        live_listing_provider=cached_provider,
    )
    work = CommuteConstraint(
        label="Work",
        destination_query="Work",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )

    # Turn 1: strict 35,000 budget -> loc 1 dropped as noListings, loc 2/3/4 verified
    strict = service.search(
        SearchCriteria(commute_constraints=(work,), budget=Budget(max_deposit=35_000))
    )
    assert inner.calls == [1, 2, 3, 4]
    assert strict.live_verification is not None
    assert [c.location_id for c in strict.live_verification.verified] == [2, 3, 4]
    assert [c.location_id for c in strict.candidates] == [2, 3, 4]

    # Turn 2: relaxed 50,000 budget -> loc 1 NOT banned, served from SQLite cache (0 new scrapes!)
    relaxed_criteria = SearchCriteria(
        commute_constraints=(work,),
        budget=Budget(max_deposit=50_000),
    )
    relaxed = service.search(relaxed_criteria)
    assert inner.calls == [1, 2, 3, 4]  # zero extra network lookups!
    assert relaxed.live_verification is not None
    assert [c.location_id for c in relaxed.live_verification.verified] == [1, 2, 3, 4]
    assert relaxed.live_verification.unchecked == ()

    # Re-sorting by lowest_price reuses cached responses with zero extra scrapes
    resorted = service.re_sort_result(
        relaxed,
        SearchCriteria(
            commute_constraints=(work,),
            budget=Budget(max_deposit=50_000),
            sort_criterion=SortCriterion.lowest_price(),
        ),
    )
    assert inner.calls == [1, 2, 3, 4]
    assert resorted.live_verification is not None
    assert [c.location_id for c in resorted.live_verification.verified] == [4, 3, 2, 1]
    assert resorted.live_verification.unchecked == ()


def test_search_service_verify_more_candidates_scans_next_batch_of_unchecked() -> None:
    dest = GeocodedLocation(query="Work", lat=37.50, lon=127.03)
    iso = _rect(127.00, 37.49, 127.06, 37.53)
    txs = [_sample_tx(i, lon=127.02, lat=37.50, amount=30_000) for i in range(1, 16)]
    responses: dict[int, LiveListingFetchResult | Exception] = {
        i: _live_result(f"a-{i}") for i in range(1, 11)
    }
    responses.update(
        {
            11: LiveListingFetchResult(status=LiveListingsStatus.UNAVAILABLE),  # dropped in batch 2
            12: _live_result("a-12"),
            13: LiveListingError("transient timeout"),  # unverified in batch 2
            14: _live_result("a-14"),
            15: _live_result("a-15"),
        }
    )
    provider = _StubLiveListingProvider(responses)
    service = SearchService(
        geocoder=_StubGeocoder({"Work": dest}),
        isochrone_provider=_StubIsochroneProvider({(dest.lat, dest.lon): iso}),
        housing_repo=_SpatialStubHousingRepo(txs),
        live_listing_provider=provider,
    )
    criteria = SearchCriteria(
        commute_constraints=(
            CommuteConstraint(
                label="Work",
                destination_query="Work",
                max_travel_minutes=30,
                priority=Priority.REQUIRED,
            ),
        ),
        budget=Budget(max_deposit=40_000),
    )

    initial = service.search(criteria)
    assert provider.calls == list(range(1, 11))
    assert initial.live_verification is not None
    assert [c.location_id for c in initial.live_verification.verified] == list(range(1, 11))
    assert [c.location_id for c in initial.live_verification.unchecked] == [11, 12, 13, 14, 15]

    more = service.verify_more_candidates(initial, criteria)
    assert provider.calls == list(range(1, 16))
    assert more.live_verification is not None
    assert [c.location_id for c in more.live_verification.verified] == [*range(1, 11), 12, 14, 15]
    assert [c.location_id for c in more.live_verification.unverified] == [13]
    assert more.live_verification.unchecked == ()
    assert more.live_verification.scanned_count == 15
    assert more.outcome is SearchOutcome.TOO_MANY

