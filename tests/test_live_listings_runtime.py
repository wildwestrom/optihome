"""Integration tests for live listings wiring in OptiHomeRuntime, WizardState, and RunLogger."""

from __future__ import annotations

import threading
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from optihome.adapters import (
    CachedLiveListingProvider,
    NaverLandListingProvider,
    SqliteApiCache,
)
from optihome.app.run_logger import InMemoryRunLogSink
from optihome.app.runtime import OptiHomeRuntime
from optihome.domain import (
    Candidate,
    CommuteConstraint,
    ConstraintUpdate,
    Deal,
    GeocodedLocation,
    GeoPoint,
    HousingType,
    LiveListing,
    LiveListingDiagnostics,
    LiveListingFetchResult,
    LiveListingsState,
    LiveListingsStatus,
    Precision,
    Priority,
    QuestionTopic,
    RelaxationAction,
    RelaxationAttempt,
    RelaxationDecision,
    RelaxationFeedback,
    RelaxationMode,
    RelaxationStatus,
    SearchCriteria,
    SearchOutcome,
    Transaction,
    TransportMode,
    candidate_key,
)
from optihome.ports import LiveListingError, LiveListingLookupResult

_ISO: dict[str, Any] = {
    "type": "Polygon",
    "coordinates": [
        [
            [127.01, 37.49],
            [127.06, 37.49],
            [127.06, 37.53],
            [127.01, 37.53],
            [127.01, 37.49],
        ]
    ],
}


def _rect_poly(min_lon: float, max_lon: float) -> dict[str, Any]:
    return {
        "type": "Polygon",
        "coordinates": [
            [
                [min_lon, 37.49],
                [max_lon, 37.49],
                [max_lon, 37.53],
                [min_lon, 37.53],
                [min_lon, 37.49],
            ]
        ],
    }


class _StubGeocoder:
    def __init__(self, mapping: Mapping[str, GeocodedLocation | None]) -> None:
        self._mapping = dict(mapping)

    def geocode(self, query: str) -> GeocodedLocation | None:
        return self._mapping.get(query)


class _StubIsochroneProvider:
    def __init__(self, polygons: Mapping[tuple[float, float, int], dict[str, Any]]) -> None:
        self._polygons = dict(polygons)

    def get_isochrone(
        self,
        point: GeoPoint,
        max_travel_minutes: int,
        transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT,
    ) -> dict[str, Any]:
        _ = transport_mode
        return dict(
            self._polygons.get(
                (round(point.lat, 5), round(point.lon, 5), max_travel_minutes),
                _ISO,
            )
        )


class _StubHousingRepo:
    def __init__(self, transactions: Sequence[Transaction]) -> None:
        self._transactions = list(transactions)

    def query_transactions_in_area(
        self,
        area_geojson: Mapping[str, Any],
        *,
        housing_types: Sequence[HousingType] | None = None,
        deals: Sequence[Deal] | None = None,
    ) -> list[Transaction]:
        _ = area_geojson
        return [
            tx
            for tx in self._transactions
            if (housing_types is None or tx.housing_type in housing_types)
            and (deals is None or tx.deal in deals)
        ]


class _StubNeighborhoodAssessor:
    def assess(
        self,
        candidate: Candidate,
        *,
        criteria: SearchCriteria,
    ) -> None:
        _ = candidate, criteria


class _ScriptedLLM:
    def __init__(
        self,
        *,
        updates: Sequence[ConstraintUpdate] = (),
        feedbacks: Sequence[RelaxationFeedback] = (),
    ) -> None:
        self._updates = list(updates)
        self._feedbacks = list(feedbacks)

    def parse_constraints(
        self,
        user_text: str,
        *,
        current_criteria: SearchCriteria,
        current_topic: QuestionTopic | None,
    ) -> ConstraintUpdate:
        _ = user_text, current_criteria, current_topic
        if not self._updates:
            return ConstraintUpdate()
        return self._updates.pop(0) if len(self._updates) > 1 else self._updates[0]

    def parse_relaxation_reply(
        self,
        user_text: str,
        *,
        current_criteria: SearchCriteria,
        pending_relaxation: RelaxationAttempt | None,
        locked_actions: frozenset[RelaxationAction],
    ) -> RelaxationFeedback:
        _ = user_text, current_criteria, pending_relaxation, locked_actions
        if not self._feedbacks:
            return RelaxationFeedback()
        return self._feedbacks.pop(0) if len(self._feedbacks) > 1 else self._feedbacks[0]

    def generate_prompt(
        self,
        *,
        topic: QuestionTopic | None,
        outcome: SearchOutcome | None,
        criteria: SearchCriteria,
        candidate_count: int | None,
        last_user_text: str | None = None,
        relaxation: RelaxationAttempt | None = None,
    ) -> str:
        _ = topic, outcome, criteria, candidate_count, last_user_text, relaxation
        return "Prompt"


class _ScriptedClassifier:
    def __init__(
        self,
        *,
        decisions: Sequence[RelaxationDecision] = (),
        started_event: threading.Event | None = None,
        gate: threading.Event | None = None,
    ) -> None:
        self._decisions = list(decisions)
        self._started = started_event
        self._gate = gate

    def choose_next_topic(
        self,
        *,
        available_topics: Sequence[QuestionTopic],
        criteria: SearchCriteria,
        candidate_count: int,
        last_user_text: str | None = None,
    ) -> QuestionTopic:
        _ = criteria, candidate_count, last_user_text
        return available_topics[0]

    def choose_relaxation(
        self,
        *,
        available_actions: Sequence[RelaxationAction],
        criteria: SearchCriteria,
        candidate_count: int,
        last_user_text: str | None = None,
    ) -> RelaxationDecision:
        _ = criteria, candidate_count, last_user_text
        if self._started is not None:
            self._started.set()
        if self._gate is not None:
            self._gate.wait(timeout=5.0)
        if self._decisions:
            return self._decisions.pop(0) if len(self._decisions) > 1 else self._decisions[0]
        return RelaxationDecision(action=available_actions[0], mode=RelaxationMode.PROPOSE)


class _FakeLiveListingProvider:
    """Controllable diagnostic LiveListingProvider tracking calls and shutdown."""

    def __init__(
        self,
        responses_by_location: Mapping[int, Sequence[LiveListingFetchResult | Exception]],
        *,
        complex_ids: Mapping[int, str] | None = None,
    ) -> None:
        self._responses: dict[int, list[LiveListingFetchResult | Exception]] = {
            loc_id: list(items) for loc_id, items in responses_by_location.items()
        }
        self._complex_ids = dict(complex_ids or {})
        self.calls: list[tuple[int, bool]] = []
        self.closed = False

    def get_cached_listings(self, candidate: Candidate) -> LiveListingFetchResult | None:
        _ = candidate
        return None

    def fetch_listings_with_diagnostics(
        self,
        candidate: Candidate,
        *,
        force_refresh: bool = False,
    ) -> LiveListingLookupResult:
        self.calls.append((candidate.location_id, force_refresh))
        queue = self._responses.get(candidate.location_id, [])
        if not queue:
            result = LiveListingFetchResult(status=LiveListingsStatus.UNAVAILABLE)
        else:
            outcome = queue.pop(0) if len(queue) > 1 else queue[0]
            if isinstance(outcome, Exception):
                raise outcome
            result = outcome
        complex_id = self._complex_ids.get(candidate.location_id)
        return LiveListingLookupResult(
            result=result,
            diagnostics=LiveListingDiagnostics(
                cache_hit=False,
                outcome=result.status,
                force_refresh=force_refresh,
                total_fetched_count=len(result.listings),
                complex_id=complex_id,
                fetched_at=result.fetched_at,
                duration_ms=12.5,
            ),
        )

    def fetch_listings(
        self,
        candidate: Candidate,
        *,
        force_refresh: bool = False,
    ) -> LiveListingFetchResult:
        return self.fetch_listings_with_diagnostics(
            candidate,
            force_refresh=force_refresh,
        ).result

    def close(self) -> None:
        self.closed = True


def _sample_transactions(count: int = 4) -> list[Transaction]:
    return [
        Transaction(
            location_id=idx,
            sigungu="서울특별시 강남구",
            road=f"역삼동 {100 + idx}",
            building_name=f"역삼 아파트 {idx}단지",
            lat=37.505,
            lon=127.015 + idx * 0.004,
            precision=Precision.ROAD_ADDR,
            housing_type=HousingType.APARTMENT,
            deal=Deal.JEONSE,
            amount_manwon=45_000,
            monthly_rent_manwon=0,
            floor_space=84.5,
            contract_date="2026-01-10",
        )
        for idx in range(1, count + 1)
    ]


def _make_listing(
    article_id: str,
    *,
    deal: Deal = Deal.JEONSE,
    amount_manwon: int = 45_000,
    monthly_rent_manwon: int = 0,
    floor_space_m2: float | None = 84.5,
    complex_id: str | None = "119219",
) -> LiveListing:
    return LiveListing(
        article_id=article_id,
        housing_type=HousingType.APARTMENT,
        deal=deal,
        amount_manwon=amount_manwon,
        monthly_rent_manwon=monthly_rent_manwon,
        floor_space_m2=floor_space_m2,
        floor_info="7/15",
        building_name="역삼 아파트 1단지",
        complex_id=complex_id,
        listing_url=f"https://fin.land.naver.com/articles/{article_id}",
    )


def _work_constraint(minutes: int = 30) -> tuple[CommuteConstraint, GeocodedLocation]:
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=minutes,
        priority=Priority.REQUIRED,
    )
    geo = GeocodedLocation(
        query="서울특별시 강남구 테헤란로 152",
        lat=37.50002,
        lon=127.03654,
        road_address="서울특별시 강남구 테헤란로 152",
    )
    return work, geo


def test_runtime_wires_default_cached_live_listing_provider_and_shuts_down_cleanly(
    tmp_path: Path,
) -> None:
    fake_provider = _FakeLiveListingProvider({})
    with OptiHomeRuntime(
        cache_path=tmp_path / "cache.sqlite",
        geocoder=_StubGeocoder({}),
        isochrone_provider=_StubIsochroneProvider({}),
        housing_repo=_StubHousingRepo([]),
        llm=_ScriptedLLM(),
        classifier=_ScriptedClassifier(),
        neighborhood_assessor=_StubNeighborhoodAssessor(),
        live_listing_provider=fake_provider,
    ) as runtime:
        assert isinstance(runtime.live_listing_provider, CachedLiveListingProvider)
        assert runtime.live_listing_provider.cache is runtime.api_cache
        assert not fake_provider.closed
    assert fake_provider.closed

    # Default construction wraps NaverLandListingProvider in CachedLiveListingProvider
    with OptiHomeRuntime(
        cache_path=tmp_path / "default_cache.sqlite",
        geocoder=_StubGeocoder({}),
        isochrone_provider=_StubIsochroneProvider({}),
        housing_repo=_StubHousingRepo([]),
        llm=_ScriptedLLM(),
        classifier=_ScriptedClassifier(),
        neighborhood_assessor=_StubNeighborhoodAssessor(),
    ) as default_runtime:
        assert isinstance(default_runtime.live_listing_provider, CachedLiveListingProvider)
        assert default_runtime.live_listing_provider.cache is default_runtime.api_cache
        assert isinstance(default_runtime.live_listing_provider._inner, NaverLandListingProvider)


def test_runtime_rejects_cached_live_listing_provider_with_foreign_cache(
    tmp_path: Path,
) -> None:
    shared_cache = SqliteApiCache(tmp_path / "shared.sqlite")
    other_cache = SqliteApiCache(tmp_path / "other.sqlite")
    foreign = CachedLiveListingProvider(
        inner=_FakeLiveListingProvider({}),
        cache=other_cache,
    )
    with pytest.raises(ValueError, match="CachedLiveListingProvider"):
        OptiHomeRuntime(
            api_cache=shared_cache,
            geocoder=_StubGeocoder({}),
            isochrone_provider=_StubIsochroneProvider({}),
            housing_repo=_StubHousingRepo([]),
            llm=_ScriptedLLM(),
            classifier=_ScriptedClassifier(),
            neighborhood_assessor=_StubNeighborhoodAssessor(),
            live_listing_provider=foreign,
        )


def test_runtime_live_listings_fetch_filter_cache_peek_and_single_candidate_refresh(
    tmp_path: Path,
) -> None:
    work, geo = _work_constraint(30)
    c1_initial = LiveListingFetchResult(
        status=LiveListingsStatus.READY,
        listings=(
            _make_listing("a1", deal=Deal.JEONSE, amount_manwon=45_000, floor_space_m2=84.5),
            _make_listing("a2", deal=Deal.JEONSE, amount_manwon=70_000, floor_space_m2=84.5),
            _make_listing("a3", deal=Deal.SALE, amount_manwon=40_000, floor_space_m2=84.5),
            _make_listing("a4", deal=Deal.JEONSE, amount_manwon=42_000, floor_space_m2=45.0),
        ),
    )
    c1_refreshed = LiveListingFetchResult(
        status=LiveListingsStatus.READY,
        listings=(
            _make_listing("a1", deal=Deal.JEONSE, amount_manwon=45_000, floor_space_m2=84.5),
            _make_listing("a5", deal=Deal.JEONSE, amount_manwon=48_000, floor_space_m2=72.0),
        ),
    )
    c2_initial = LiveListingFetchResult(
        status=LiveListingsStatus.READY,
        listings=(
            _make_listing(
                "b1",
                deal=Deal.JEONSE,
                amount_manwon=44_000,
                floor_space_m2=75.0,
                complex_id="220000",
            ),
        ),
    )
    c3_unavailable = LiveListingFetchResult(status=LiveListingsStatus.UNAVAILABLE)
    c4_initial = LiveListingFetchResult(
        status=LiveListingsStatus.READY,
        listings=(
            _make_listing(
                "d1",
                deal=Deal.JEONSE,
                amount_manwon=46_000,
                floor_space_m2=80.0,
                complex_id="440000",
            ),
        ),
    )
    c5_unavailable = LiveListingFetchResult(status=LiveListingsStatus.UNAVAILABLE)
    provider = _FakeLiveListingProvider(
        {
            1: [c1_initial, c1_refreshed],
            2: [c2_initial],
            3: [c3_unavailable],
            4: [c4_initial],
            5: [c5_unavailable],
        },
        complex_ids={1: "119219", 2: "220000", 4: "440000"},
    )
    update = ConstraintUpdate(
        commute_constraints=(work,),
        deals=(Deal.JEONSE,),
        budget_max_deposit=50_000,
        min_floor_space=60.0,
    )

    with OptiHomeRuntime(
        cache_path=tmp_path / "live_cache.sqlite",
        geocoder=_StubGeocoder({work.destination_query: geo}),
        isochrone_provider=_StubIsochroneProvider({(37.50002, 127.03654, 30): _ISO}),
        housing_repo=_StubHousingRepo(_sample_transactions(5)),
        llm=_ScriptedLLM(updates=[update]),
        classifier=_ScriptedClassifier(),
        neighborhood_assessor=_StubNeighborhoodAssessor(),
        live_listing_provider=provider,
    ) as runtime:
        state = runtime.handle_reply(
            runtime.initial_state(), "Work within 30m, jeonse <= 5억, >= 60m2"
        )
        assert state.last_result is not None
        assert state.last_result.live_verification is not None
        # Search pre-verified 1, 2, dropped 3 (UNAVAILABLE), verified 4 (stops at 3!), left 5 unchecked
        assert provider.calls == [(1, False), (2, False), (3, False), (4, False)]
        assert [c.location_id for c in state.last_result.live_verification.verified] == [1, 2, 4]
        assert [c.location_id for c in state.last_result.live_verification.unchecked] == [5]

        k1 = candidate_key(state.last_result.candidates[0])
        k2 = candidate_key(state.last_result.candidates[1])
        k5 = candidate_key(state.last_result.candidates[3])

        # Selecting verified candidate 1 immediately exposes pre-loaded live listings (0 extra scrapes)
        state = runtime.select_candidate(state, k1)
        assert provider.calls == [(1, False), (2, False), (3, False), (4, False)]
        assert state.live_listings.status is LiveListingsStatus.READY
        assert [item.article_id for item in state.live_listings.listings] == ["a1"]
        assert state.live_listings.total_cached_count == 4
        assert state.live_listings.fetched_at is not None

        # Deselecting resets live_listings; re-selecting serves pre-loaded/cached listings without scraping
        cleared = runtime.select_candidate(state, None)
        assert cleared.live_listings == LiveListingsState()
        reselected = runtime.select_candidate(cleared, k1)
        assert provider.calls == [(1, False), (2, False), (3, False), (4, False)]
        assert reselected.live_listings.status is LiveListingsStatus.READY
        assert [item.article_id for item in reselected.live_listings.listings] == ["a1"]
        assert reselected.live_listings.total_cached_count == 4

        # Selecting unchecked candidate 5 leaves live_listings IDLE until explicitly fetched
        s5_cold = runtime.select_candidate(reselected, k5)
        assert s5_cold.live_listings == LiveListingsState()
        assert provider.calls == [(1, False), (2, False), (3, False), (4, False)]

        s5 = runtime.fetch_live_listings(s5_cold)
        assert provider.calls == [(1, False), (2, False), (3, False), (4, False), (5, False)]
        assert s5.live_listings.status is LiveListingsStatus.UNAVAILABLE
        assert s5.live_listings.total_cached_count == 0
        assert s5.live_listings.listings == ()

        # Re-selecting candidate 5 auto-populates cached UNAVAILABLE without scraping
        s5_re = runtime.select_candidate(runtime.select_candidate(s5, None), k5)
        assert provider.calls == [(1, False), (2, False), (3, False), (4, False), (5, False)]
        assert s5_re.live_listings.status is LiveListingsStatus.UNAVAILABLE

        # Single-candidate force_refresh=True busts ONLY candidate 1
        s1_again = runtime.select_candidate(s5_re, k1)
        s1_refreshed = runtime.fetch_live_listings(s1_again, force_refresh=True)
        assert provider.calls == [
            (1, False),
            (2, False),
            (3, False),
            (4, False),
            (5, False),
            (1, True),
        ]
        assert [item.article_id for item in s1_refreshed.live_listings.listings] == ["a1", "a5"]
        assert s1_refreshed.live_listings.total_cached_count == 2
        assert s1_refreshed.live_listings.cache_hit is False

        # Candidate 2's cache entry was NOT busted
        s2_cached = runtime.select_candidate(s1_refreshed, k2)
        assert provider.calls == [
            (1, False),
            (2, False),
            (3, False),
            (4, False),
            (5, False),
            (1, True),
        ]
        assert s2_cached.live_listings.status is LiveListingsStatus.READY
        assert [item.article_id for item in s2_cached.live_listings.listings] == ["b1"]


def test_runtime_refilters_cached_live_listings_on_criteria_change_without_scraping(
    tmp_path: Path,
) -> None:
    work, geo = _work_constraint(30)
    c1_listings = LiveListingFetchResult(
        status=LiveListingsStatus.READY,
        listings=(
            _make_listing("a_small", deal=Deal.JEONSE, amount_manwon=42_000, floor_space_m2=45.0),
            _make_listing("a_mid", deal=Deal.JEONSE, amount_manwon=45_000, floor_space_m2=84.5),
            _make_listing("a_pricey", deal=Deal.JEONSE, amount_manwon=70_000, floor_space_m2=95.0),
        ),
    )
    c2_listings = LiveListingFetchResult(
        status=LiveListingsStatus.READY,
        listings=(
            _make_listing("b_mid", deal=Deal.JEONSE, amount_manwon=45_000, floor_space_m2=84.5),
        ),
    )
    c3_listings = LiveListingFetchResult(
        status=LiveListingsStatus.READY,
        listings=(
            _make_listing("c_mid", deal=Deal.JEONSE, amount_manwon=45_000, floor_space_m2=84.5),
        ),
    )
    provider = _FakeLiveListingProvider(
        {1: [c1_listings], 2: [c2_listings], 3: [c3_listings]},
        complex_ids={1: "119219", 2: "220000", 3: "330000"},
    )

    updates = [
        ConstraintUpdate(
            commute_constraints=(work,),
            deals=(Deal.JEONSE,),
            budget_max_deposit=50_000,
            min_floor_space=60.0,
        ),
        # Turn 2: widen budget to 80_000 and lower min_floor_space to 40 -> all 3 listings match
        ConstraintUpdate(budget_max_deposit=80_000, min_floor_space=40.0),
        # Turn 3: tighten budget to 30_000 -> candidate 1 drops out of search results
        ConstraintUpdate(budget_max_deposit=30_000),
    ]

    with OptiHomeRuntime(
        cache_path=tmp_path / "criteria_refilter.sqlite",
        geocoder=_StubGeocoder({work.destination_query: geo}),
        isochrone_provider=_StubIsochroneProvider({(37.50002, 127.03654, 30): _ISO}),
        housing_repo=_StubHousingRepo(_sample_transactions(4)),
        llm=_ScriptedLLM(updates=updates),
        classifier=_ScriptedClassifier(),
        neighborhood_assessor=_StubNeighborhoodAssessor(),
        live_listing_provider=provider,
    ) as runtime:
        s1 = runtime.handle_reply(runtime.initial_state(), "Work within 30m, <= 5억, >= 60m2")
        assert s1.last_result is not None
        assert provider.calls == [(1, False), (2, False), (3, False)]
        k1 = candidate_key(s1.last_result.candidates[0])
        s1 = runtime.select_candidate(s1, k1)
        assert [item.article_id for item in s1.live_listings.listings] == ["a_mid"]
        assert s1.live_listings.total_cached_count == 3

        # Turn 2 changes criteria: candidate 1 remains selected and cached listings re-filter with 0 scrapes
        s2 = runtime.handle_reply(s1, "Raise budget to 8억 and >= 40m2")
        assert provider.calls == [(1, False), (2, False), (3, False)]
        assert s2.selected_candidate_key == k1
        assert s2.live_listings.status is LiveListingsStatus.READY
        assert [item.article_id for item in s2.live_listings.listings] == [
            "a_small",
            "a_mid",
            "a_pricey",
        ]
        assert s2.live_listings.total_cached_count == 3
        assert s2.live_listings.cache_hit is True

        # Turn 3 excludes candidate 1 from search results -> clears selection and live_listings
        s3 = runtime.handle_reply(s2, "Actually max 3억")
        assert provider.calls == [(1, False), (2, False), (3, False)]
        assert s3.selected_candidate_key is None
        assert s3.live_listings == LiveListingsState()


def test_runtime_refilters_cached_live_listings_when_relaxation_updates_criteria(
    tmp_path: Path,
) -> None:
    work_10, geo = _work_constraint(10)
    started = threading.Event()
    gate = threading.Event()
    txs = [
        Transaction(
            location_id=1,
            sigungu="서울특별시 강남구",
            road="역삼동 101",
            building_name="역삼 아파트 1단지",
            lat=37.505,
            lon=127.015,
            precision=Precision.ROAD_ADDR,
            housing_type=HousingType.APARTMENT,
            deal=Deal.JEONSE,
            amount_manwon=45_000,
            monthly_rent_manwon=0,
            floor_space=84.5,
            contract_date="2026-01-10",
        ),
        Transaction(
            location_id=2,
            sigungu="서울특별시 강남구",
            road="역삼동 102",
            building_name="역삼 아파트 2단지",
            lat=37.505,
            lon=127.015,
            precision=Precision.ROAD_ADDR,
            housing_type=HousingType.APARTMENT,
            deal=Deal.JEONSE,
            amount_manwon=52_000,
            monthly_rent_manwon=0,
            floor_space=84.5,
            contract_date="2026-01-10",
        ),
        Transaction(
            location_id=3,
            sigungu="서울특별시 강남구",
            road="역삼동 103",
            building_name="역삼 아파트 3단지",
            lat=37.505,
            lon=127.015,
            precision=Precision.ROAD_ADDR,
            housing_type=HousingType.APARTMENT,
            deal=Deal.JEONSE,
            amount_manwon=54_000,
            monthly_rent_manwon=0,
            floor_space=84.5,
            contract_date="2026-01-10",
        ),
    ]
    c1_listings = LiveListingFetchResult(
        status=LiveListingsStatus.READY,
        listings=(
            _make_listing("a_45", deal=Deal.JEONSE, amount_manwon=45_000, floor_space_m2=84.5),
            _make_listing("a_53", deal=Deal.JEONSE, amount_manwon=53_000, floor_space_m2=84.5),
        ),
    )
    c2_listings = LiveListingFetchResult(
        status=LiveListingsStatus.READY,
        listings=(
            _make_listing("b_52", deal=Deal.JEONSE, amount_manwon=52_000, floor_space_m2=84.5),
        ),
    )
    c3_listings = LiveListingFetchResult(
        status=LiveListingsStatus.READY,
        listings=(
            _make_listing("c_54", deal=Deal.JEONSE, amount_manwon=54_000, floor_space_m2=84.5),
        ),
    )
    provider = _FakeLiveListingProvider(
        {1: [c1_listings], 2: [c2_listings], 3: [c3_listings]},
        complex_ids={1: "119219", 2: "220000", 3: "330000"},
    )

    with OptiHomeRuntime(
        cache_path=tmp_path / "relax_live_cache.sqlite",
        geocoder=_StubGeocoder({work_10.destination_query: geo}),
        isochrone_provider=_StubIsochroneProvider(
            {(37.50002, 127.03654, 10): _rect_poly(127.014, 127.016)}
        ),
        housing_repo=_StubHousingRepo(txs),
        llm=_ScriptedLLM(
            updates=[
                ConstraintUpdate(
                    commute_constraints=(work_10,),
                    deals=(Deal.JEONSE,),
                    budget_max_deposit=48_000,
                )
            ]
        ),
        classifier=_ScriptedClassifier(
            decisions=[
                RelaxationDecision(
                    action=RelaxationAction.INCREASE_BUDGET,
                    mode=RelaxationMode.AUTO_APPLY,
                )
            ],
            started_event=started,
            gate=gate,
        ),
        neighborhood_assessor=_StubNeighborhoodAssessor(),
        live_listing_provider=provider,
    ) as runtime:
        state = runtime.handle_reply(runtime.initial_state(), "Work within 10m, <= 4.8억")
        assert state.relaxation_status is RelaxationStatus.RUNNING
        assert started.wait(timeout=3.0)
        assert state.last_result is not None
        assert provider.calls == [(1, False)]
        k1 = candidate_key(state.last_result.candidates[0])

        state = runtime.select_candidate(state, k1)
        assert [item.article_id for item in state.live_listings.listings] == ["a_45"]

        # Unblock background relaxation which increases budget (+20% -> 57_600) via AUTO_APPLY
        gate.set()
        settled = state
        for _ in range(50):
            settled = runtime.poll_relaxation(settled)
            if settled.relaxation_status is not RelaxationStatus.RUNNING:
                break
            threading.Event().wait(0.02)

        assert settled.relaxation_status is RelaxationStatus.READY
        assert settled.selected_candidate_key == k1
        # Candidate 1 was served from SQLite cache (not re-scraped); only new candidates 2 & 3 were fetched
        assert provider.calls == [(1, False), (2, False), (3, False)]
        assert settled.live_listings.status is LiveListingsStatus.READY
        assert [item.article_id for item in settled.live_listings.listings] == ["a_45", "a_53"]
        assert settled.live_listings.total_cached_count == 2
        assert settled.live_listings.cache_hit is True


def test_runtime_live_listings_errors_and_run_logger_jsonl_trace_events(
    tmp_path: Path,
) -> None:
    work, geo = _work_constraint(30)
    sink = InMemoryRunLogSink()
    pre_ready = LiveListingFetchResult(
        status=LiveListingsStatus.READY,
        listings=(
            _make_listing("pre-ok", deal=Deal.JEONSE, amount_manwon=45_000, floor_space_m2=84.5),
        ),
    )
    c4_ready = LiveListingFetchResult(
        status=LiveListingsStatus.READY,
        listings=(
            _make_listing("a1", deal=Deal.JEONSE, amount_manwon=45_000, floor_space_m2=84.5),
            _make_listing("a2", deal=Deal.JEONSE, amount_manwon=90_000, floor_space_m2=84.5),
        ),
    )
    c5_error = LiveListingError(
        "Naver Land returned HTTP 429",
        diagnostics=LiveListingDiagnostics(
            cache_hit=False,
            outcome=LiveListingsStatus.FAILED,
            force_refresh=False,
            total_fetched_count=0,
            complex_id="220000",
            duration_ms=55.0,
        ),
    )
    c6_unavail = LiveListingFetchResult(status=LiveListingsStatus.UNAVAILABLE)
    provider = _FakeLiveListingProvider(
        {
            1: [pre_ready],
            2: [pre_ready],
            3: [pre_ready],
            4: [c4_ready],
            5: [c5_error, RuntimeError("Unexpected Playwright crash")],
            6: [c6_unavail],
        },
        complex_ids={4: "119219", 5: "220000"},
    )
    update = ConstraintUpdate(
        commute_constraints=(work,),
        deals=(Deal.JEONSE,),
        budget_max_deposit=50_000,
    )

    with OptiHomeRuntime(
        cache_path=tmp_path / "trace_live.sqlite",
        geocoder=_StubGeocoder({work.destination_query: geo}),
        isochrone_provider=_StubIsochroneProvider({(37.50002, 127.03654, 30): _ISO}),
        housing_repo=_StubHousingRepo(_sample_transactions(6)),
        llm=_ScriptedLLM(updates=[update]),
        classifier=_ScriptedClassifier(),
        neighborhood_assessor=_StubNeighborhoodAssessor(),
        live_listing_provider=provider,
        log_sink=sink,
    ) as runtime:
        s0 = runtime.initial_state(run_id="run-live-trace")

        # Calling fetch_live_listings without a selected candidate raises ValueError & logs error
        with pytest.raises(ValueError, match="selected"):
            runtime.fetch_live_listings(s0)

        s1 = runtime.handle_reply(s0, "Work within 30m, <= 5억")
        assert s1.last_result is not None
        # Candidates 1..3 verified during search; 4..6 remain unchecked for on-demand inspection tests
        k4 = candidate_key(s1.last_result.candidates[3])
        k5 = candidate_key(s1.last_result.candidates[4])
        k6 = candidate_key(s1.last_result.candidates[5])

        # 1. Cold READY (miss)
        s_c4 = runtime.fetch_live_listings(runtime.select_candidate(s1, k4))
        assert s_c4.live_listings.status is LiveListingsStatus.READY
        assert s_c4.live_listings_diagnostics is not None
        assert s_c4.live_listings_diagnostics.matched_count == 1
        assert s_c4.live_listings_diagnostics.total_fetched_count == 2

        # 2. Warm READY (SQLite cache hit via explicit fetch_live_listings)
        s_c4_hit = runtime.fetch_live_listings(s_c4)
        assert s_c4_hit.live_listings.cache_hit is True

        # 3. Single-candidate force_refresh=True
        s_c4_ref = runtime.fetch_live_listings(s_c4_hit, force_refresh=True)
        assert s_c4_ref.live_listings.cache_hit is False

        # 4. Handled LiveListingError -> LiveListingsState(FAILED), not cached
        s_c5 = runtime.select_candidate(s_c4_ref, k5)
        s_c5_err = runtime.fetch_live_listings(s_c5)
        assert s_c5_err.live_listings == LiveListingsState(
            status=LiveListingsStatus.FAILED,
            error="Naver Land returned HTTP 429",
        )
        assert s_c5_err.live_listings_diagnostics is not None
        assert s_c5_err.live_listings_diagnostics.outcome is LiveListingsStatus.FAILED
        assert s_c5_err.error_diagnostics is not None
        assert s_c5_err.error_diagnostics.error_type == "LiveListingError"
        # Deselecting clears the live-listings error_diagnostics cleanly
        assert runtime.select_candidate(s_c5_err, None).error_diagnostics is None

        # 5. Unhandled RuntimeError -> logs live_listings(failed) + error(handled=False) and re-raises
        with pytest.raises(RuntimeError, match="Unexpected Playwright crash"):
            runtime.fetch_live_listings(s_c5_err)

        # 6. UNAVAILABLE
        s_c6 = runtime.fetch_live_listings(runtime.select_candidate(s_c5_err, k6))
        assert s_c6.live_listings.status is LiveListingsStatus.UNAVAILABLE

    live_evts = [
        r for r in sink.records(run_id="run-live-trace") if r["event"] == "live_listings"
    ]
    assert len(live_evts) == 6
    miss_evt, hit_evt, refresh_evt, handled_err_evt, unhandled_err_evt, unavail_evt = live_evts

    assert miss_evt["payload"]["cache_hit"] is False
    assert miss_evt["payload"]["outcome"] == "ready"
    assert miss_evt["payload"]["force_refresh"] is False
    assert miss_evt["payload"]["total_fetched_count"] == 2
    assert miss_evt["payload"]["matched_count"] == 1
    assert miss_evt["payload"]["complex_id"] == "119219"
    assert miss_evt["payload"]["candidate_key"] == [4, "apartment", "jeonse"]
    assert miss_evt["payload"]["error"] is None

    assert hit_evt["payload"]["cache_hit"] is True
    assert hit_evt["payload"]["outcome"] == "ready"
    assert hit_evt["payload"]["matched_count"] == 1

    assert refresh_evt["payload"]["cache_hit"] is False
    assert refresh_evt["payload"]["force_refresh"] is True
    assert refresh_evt["payload"]["matched_count"] == 1

    assert handled_err_evt["payload"]["outcome"] == "failed"
    assert handled_err_evt["payload"]["complex_id"] == "220000"
    assert handled_err_evt["payload"]["candidate_key"] == [5, "apartment", "jeonse"]
    assert handled_err_evt["payload"]["error"]["error_type"] == "LiveListingError"
    assert "Traceback (most recent call last):" in handled_err_evt["payload"]["error"]["traceback"]

    assert unhandled_err_evt["payload"]["outcome"] == "failed"
    assert unhandled_err_evt["payload"]["error"]["error_type"] == "RuntimeError"

    assert unavail_evt["payload"]["outcome"] == "unavailable"
    assert unavail_evt["payload"]["matched_count"] == 0
    assert unavail_evt["payload"]["candidate_key"] == [6, "apartment", "jeonse"]

    error_evts = [
        r
        for r in sink.records(run_id="run-live-trace")
        if r["event"] == "error" and r["payload"].get("operation") == "fetch_live_listings"
    ]
    assert len(error_evts) == 3
    assert error_evts[0]["payload"]["handled"] is False
    assert error_evts[0]["payload"]["error_type"] == "ValueError"
    assert error_evts[1]["payload"]["handled"] is True
    assert error_evts[1]["payload"]["error_type"] == "LiveListingError"
    assert error_evts[2]["payload"]["handled"] is False
    assert error_evts[2]["payload"]["error_type"] == "RuntimeError"


def test_runtime_live_shortfall_triggers_relaxation_reuses_cache_and_verify_more(
    tmp_path: Path,
) -> None:
    work, geo = _work_constraint(30)
    sink = InMemoryRunLogSink()
    # 6 historical candidates under <= 4.5억, but only loc 1 has a live listing <= 4.5억!
    # Locs 2, 3, 4, 5, 6 have live listings at 5.0억 -> initially dropped as noListings -> TOO_FEW!
    # Relaxation increases budget (+20% -> 5.4억) -> re-uses SQLite cache with 0 extra scrapes!
    txs = _sample_transactions(6)
    provider = _FakeLiveListingProvider(
        {
            1: [
                LiveListingFetchResult(
                    status=LiveListingsStatus.READY,
                    listings=(_make_listing("l-1", amount_manwon=44_000),),
                )
            ],
            2: [
                LiveListingFetchResult(
                    status=LiveListingsStatus.READY,
                    listings=(_make_listing("l-2", amount_manwon=50_000),),
                )
            ],
            3: [
                LiveListingFetchResult(
                    status=LiveListingsStatus.READY,
                    listings=(_make_listing("l-3", amount_manwon=50_000),),
                )
            ],
            4: [
                LiveListingFetchResult(
                    status=LiveListingsStatus.READY,
                    listings=(_make_listing("l-4", amount_manwon=50_000),),
                )
            ],
            5: [
                LiveListingFetchResult(
                    status=LiveListingsStatus.READY,
                    listings=(_make_listing("l-5", amount_manwon=50_000),),
                )
            ],
            6: [
                LiveListingFetchResult(
                    status=LiveListingsStatus.READY,
                    listings=(_make_listing("l-6", amount_manwon=50_000),),
                )
            ],
        }
    )

    with OptiHomeRuntime(
        cache_path=tmp_path / "shortfall_relax_cache.sqlite",
        geocoder=_StubGeocoder({work.destination_query: geo}),
        isochrone_provider=_StubIsochroneProvider({(37.50002, 127.03654, 30): _ISO}),
        housing_repo=_StubHousingRepo(txs),
        llm=_ScriptedLLM(
            updates=[
                ConstraintUpdate(
                    commute_constraints=(work,),
                    deals=(Deal.JEONSE,),
                    budget_max_deposit=45_000,
                )
            ],
            feedbacks=[RelaxationFeedback(accept_relaxed=True)],
        ),
        classifier=_ScriptedClassifier(
            decisions=[
                RelaxationDecision(
                    action=RelaxationAction.INCREASE_BUDGET,
                    mode=RelaxationMode.AUTO_APPLY,
                )
            ]
        ),
        neighborhood_assessor=_StubNeighborhoodAssessor(),
        live_listing_provider=provider,
        log_sink=sink,
    ) as runtime:
        s0 = runtime.initial_state(run_id="run-shortfall-relax")
        s1 = runtime.handle_reply(s0, "Work within 30m, jeonse <= 4.5억")
        assert s1.resolved_outcome is SearchOutcome.TOO_FEW
        assert s1.relaxation_status is RelaxationStatus.RUNNING
        assert s1.last_result is not None
        assert s1.last_result.live_verification is not None
        assert [c.location_id for c in s1.last_result.live_verification.verified] == [1]
        assert len(provider.calls) == 6  # scanned all 6 trying to reach 3 verified

        settled = s1
        for _ in range(100):
            settled = runtime.poll_relaxation(settled)
            if settled.relaxation_status is not RelaxationStatus.RUNNING:
                break
            threading.Event().wait(0.02)

        assert settled.relaxation_status is RelaxationStatus.READY
        assert settled.pending_relaxation is not None
        # Zero additional scrapes during relaxation — every complex reused SQLite cache!
        assert len(provider.calls) == 6
        assert settled.last_result is not None
        assert settled.last_result.outcome is SearchOutcome.TARGET_REACHED
        assert settled.last_result.live_verification is not None
        assert [c.location_id for c in settled.last_result.live_verification.verified] == [1, 2, 3]
        assert [c.location_id for c in settled.last_result.live_verification.unchecked] == [4, 5, 6]

        # Accept relaxed criteria and verify more unchecked candidates
        accepted = runtime.handle_reply(settled, "수락")
        assert accepted.resolved_outcome is SearchOutcome.TARGET_REACHED
        more = runtime.verify_more_candidates(accepted)
        assert len(provider.calls) == 6  # still 0 extra scrapes (all served from SQLite cache)
        assert more.last_result is not None
        assert more.last_result.live_verification is not None
        assert [c.location_id for c in more.last_result.live_verification.verified] == [
            1,
            2,
            3,
            4,
            5,
            6,
        ]
        assert more.last_result.live_verification.unchecked == ()

    assert any(
        r["event"] == "live_verification_more" for r in sink.records(run_id="run-shortfall-relax")
    )


