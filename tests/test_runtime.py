"""Headless integration tests for the OptiHomeRuntime composition module."""

from __future__ import annotations

import contextlib
import sqlite3
import threading
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from housing import write_db

from optihome.adapters import (
    CachedGeocoder,
    CachedIsochroneProvider,
    CachedNeighborhoodAssessor,
    CachedTravelTimeProvider,
    HousingDBRepository,
    JevClassifier,
    SqliteApiCache,
    StructuredLLMClient,
)
from optihome.app.runtime import OptiHomeRuntime
from optihome.app.search import SearchService
from optihome.app.wizard import WizardController, WizardState
from optihome.domain import (
    Candidate,
    CommuteConstraint,
    ConstraintUpdate,
    Deal,
    GeocodedLocation,
    GeoPoint,
    HousingType,
    NeighborhoodAssessment,
    NeighborhoodAssessmentState,
    NeighborhoodAssessmentStatus,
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
from optihome.ports import NeighborhoodAssessmentError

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


class _CountingGeocoder:
    def __init__(self, mapping: Mapping[str, GeocodedLocation | None]) -> None:
        self._mapping = dict(mapping)
        self.calls: list[str] = []

    def geocode(self, query: str) -> GeocodedLocation | None:
        self.calls.append(query)
        return self._mapping.get(query)


class _CountingIsochroneProvider:
    def __init__(self, polygons: Mapping[tuple[float, float, int], dict[str, Any]]) -> None:
        self._polygons = dict(polygons)
        self.calls: list[tuple[GeoPoint, int, TransportMode]] = []

    def get_isochrone(
        self,
        point: GeoPoint,
        max_travel_minutes: int,
        transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT,
    ) -> dict[str, Any]:
        self.calls.append((point, max_travel_minutes, transport_mode))
        return dict(
            self._polygons.get(
                (round(point.lat, 5), round(point.lon, 5), max_travel_minutes),
                _ISO,
            )
        )


class _StaticHousingRepo:
    def __init__(self, transactions: Sequence[Transaction]) -> None:
        self._transactions = list(transactions)

    def query_transactions_in_area(
        self,
        area_geojson: Mapping[str, Any],
        *,
        housing_types: Sequence[HousingType] | None = None,
        deals: Sequence[Deal] | None = None,
    ) -> list[Transaction]:
        return [
            tx
            for tx in self._transactions
            if (housing_types is None or tx.housing_type in housing_types)
            and (deals is None or tx.deal in deals)
        ]


class _CountingNeighborhoodAssessor:
    def __init__(
        self,
        *,
        results: Sequence[NeighborhoodAssessment | None | Exception] = (),
    ) -> None:
        self.calls: list[int] = []
        self._results = list(results)

    def assess(
        self,
        candidate: Candidate,
        *,
        criteria: SearchCriteria,
    ) -> NeighborhoodAssessment | None:
        self.calls.append(candidate.location_id)
        if self._results:
            outcome = self._results.pop(0) if len(self._results) > 1 else self._results[0]
            if isinstance(outcome, Exception):
                raise outcome
            return outcome
        return NeighborhoodAssessment(
            summary=f"Well-connected neighborhood around {candidate.address}.",
            highlights=("Close to transit",),
            concerns=("Busy arterial street",),
        )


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
        if relaxation is not None:
            return f"Relaxed (+{relaxation.additional_candidates}, total={candidate_count})"
        if topic is not None:
            return f"Question for {topic.value}"
        return f"Outcome {outcome.value if outcome else 'none'} ({candidate_count})"


class _ScriptedClassifier:
    def __init__(
        self,
        *,
        decisions: Sequence[RelaxationDecision] = (),
        started_event: threading.Event | None = None,
        gate: threading.Event | None = None,
    ) -> None:
        self._decisions = list(decisions)
        self._started_event = started_event
        self._gate = gate

    def choose_next_topic(
        self,
        *,
        available_topics: Sequence[QuestionTopic],
        criteria: SearchCriteria,
        candidate_count: int,
        last_user_text: str | None = None,
    ) -> QuestionTopic:
        return available_topics[0]

    def choose_relaxation(
        self,
        *,
        available_actions: Sequence[RelaxationAction],
        criteria: SearchCriteria,
        candidate_count: int,
        last_user_text: str | None = None,
    ) -> RelaxationDecision:
        if self._started_event is not None:
            self._started_event.set()
        if self._gate is not None:
            self._gate.wait(timeout=5.0)
        if self._decisions:
            return self._decisions.pop(0)
        return RelaxationDecision(action=available_actions[0], mode=RelaxationMode.AUTO_APPLY)


def _sample_transactions(count: int) -> list[Transaction]:
    return [
        Transaction(
            housing_type=HousingType.APARTMENT,
            deal=Deal.JEONSE,
            amount_manwon=35_000,
            monthly_rent_manwon=0,
            floor_space=59.5,
            location_id=i,
            precision=Precision.JIBUN,
            lat=37.50 + i * 0.001,
            lon=127.03,
            sigungu="서울특별시 강남구 역삼동",
            jibun=f"{100 + i}",
            road=f"테헤란로 {i}",
            building_name=f"테스트아파트 {i}",
            contract_date="2026-10-15",
        )
        for i in range(1, count + 1)
    ]


def test_runtime_wires_single_shared_sqlite_cache_across_all_cached_adapters(
    tmp_path: Path,
) -> None:
    cache_path = tmp_path / "shared_cache.sqlite"
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    geo = GeocodedLocation(
        query="서울특별시 강남구 테헤란로 152",
        lat=37.50002,
        lon=127.03654,
        road_address="서울특별시 강남구 테헤란로 152",
    )

    geocoder = _CountingGeocoder({"서울특별시 강남구 테헤란로 152": geo})
    isochrone = _CountingIsochroneProvider({(37.50002, 127.03654, 30): _ISO})
    assessor = _CountingNeighborhoodAssessor()
    repo = _StaticHousingRepo(_sample_transactions(5))
    llm = _ScriptedLLM(updates=[ConstraintUpdate(commute_constraints=(work,))])
    classifier = _ScriptedClassifier()

    with OptiHomeRuntime(
        cache_path=cache_path,
        geocoder=geocoder,
        isochrone_provider=isochrone,
        housing_repo=repo,
        llm=llm,
        classifier=classifier,
        neighborhood_assessor=assessor,
    ) as runtime:
        assert isinstance(runtime.geocoder, CachedGeocoder)
        assert isinstance(runtime.isochrone_provider, CachedIsochroneProvider)
        assert isinstance(runtime.neighborhood_assessor, CachedNeighborhoodAssessor)
        assert runtime.geocoder.cache is runtime.api_cache
        assert runtime.isochrone_provider.cache is runtime.api_cache
        assert runtime.neighborhood_assessor.cache is runtime.api_cache
        assert runtime.api_cache.db_path == cache_path

        state = runtime.initial_state()
        state = runtime.handle_reply(state, "Work at 테헤란로 152 within 30m")
        assert state.last_result is not None
        assert len(state.last_result.candidates) == 5

        chosen_key = candidate_key(state.last_result.candidates[0])
        state = runtime.select_candidate(state, chosen_key)
        assert runtime.inspect_candidate(state) is not None
        assert assessor.calls == []

        state = runtime.assess_neighborhood(state)
        assert state.neighborhood_assessment.status is NeighborhoodAssessmentStatus.READY
        assessment = state.neighborhood_assessment.assessment
        assert assessment is not None
        assert len(geocoder.calls) == 1
        assert len(isochrone.calls) == 1
        assert len(assessor.calls) == 1

    with contextlib.closing(sqlite3.connect(cache_path)) as con:
        namespaces = {
            row[0] for row in con.execute("SELECT DISTINCT namespace FROM api_cache").fetchall()
        }
    assert namespaces == {"geocode", "isochrone", "neighborhood_assessment"}

    # A second runtime on the same shared cache hits all three namespaces without calling inner adapters
    cold_geocoder = _CountingGeocoder({})
    cold_isochrone = _CountingIsochroneProvider({})
    cold_assessor = _CountingNeighborhoodAssessor()
    with OptiHomeRuntime(
        cache_path=cache_path,
        geocoder=cold_geocoder,
        isochrone_provider=cold_isochrone,
        housing_repo=repo,
        llm=_ScriptedLLM(updates=[ConstraintUpdate(commute_constraints=(work,))]),
        classifier=classifier,
        neighborhood_assessor=cold_assessor,
    ) as runtime2:
        s2 = runtime2.handle_reply(runtime2.initial_state(), "Work at 테헤란로 152 within 30m")
        assert s2.last_result is not None
        s2 = runtime2.select_candidate(s2, candidate_key(s2.last_result.candidates[0]))
        s2 = runtime2.assess_neighborhood(s2)
        assert s2.neighborhood_assessment.status is NeighborhoodAssessmentStatus.READY
        assert s2.neighborhood_assessment.assessment == assessment
        assert cold_geocoder.calls == []
        assert cold_isochrone.calls == []
        assert cold_assessor.calls == []


def test_runtime_shutdown_cancels_active_relaxation_and_closes_worker_pool(
    tmp_path: Path,
) -> None:
    cache_path = tmp_path / "shutdown_cache.sqlite"
    started = threading.Event()
    gate = threading.Event()
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=15,
        priority=Priority.REQUIRED,
    )
    geo = GeocodedLocation(
        query="서울특별시 강남구 테헤란로 152",
        lat=37.50002,
        lon=127.03654,
        road_address="서울특별시 강남구 테헤란로 152",
    )

    runtime = OptiHomeRuntime(
        cache_path=cache_path,
        geocoder=_CountingGeocoder({"서울특별시 강남구 테헤란로 152": geo}),
        isochrone_provider=_CountingIsochroneProvider({(37.50002, 127.03654, 15): _ISO}),
        housing_repo=_StaticHousingRepo(_sample_transactions(1)),
        llm=_ScriptedLLM(updates=[ConstraintUpdate(commute_constraints=(work,))]),
        classifier=_ScriptedClassifier(started_event=started, gate=gate),
        neighborhood_assessor=_CountingNeighborhoodAssessor(),
    )

    state = runtime.handle_reply(runtime.initial_state(), "Work at 테헤란로 152 within 15m")
    assert state.relaxation_status is RelaxationStatus.RUNNING
    assert started.wait(timeout=3.0)

    # Shutdown cancels active jobs and closes executor; subsequent shutdown is idempotent
    runtime.shutdown(wait=False)
    runtime.shutdown(wait=False)
    gate.set()
    runtime.shutdown(wait=True)

    # Submitting a new relaxation job after shutdown fails because worker pool is closed
    with pytest.raises(RuntimeError):
        runtime.relaxation_runner.start(
            criteria=state.criteria,
            original_result=state.last_result,  # type: ignore[arg-type]
        )


def _build_temp_housing_db(db_path: Path) -> Path:
    """Create a tiny spatial SQLite housing DB with locations across 10m/20m/30m rings."""
    # (id, lat, lon, precision) — all in Gangnam; distance from 127.03, 37.50 increases with id
    location_rows: list[dict[str, Any]] = []
    tx_rows: list[dict[str, Any]] = []
    for i in range(1, 13):
        lon = 127.015 + (i - 1) * 0.004  # 1: 127.015 (inside 10m), 2..4: inside 20m, 5..12: 30m
        location_rows.append(
            {
                "id": i,
                "sigungu": "서울특별시 강남구 역삼동",
                "jibun": f"{100 + i}",
                "road": f"테헤란로 {i}",
                "lat": 37.50,
                "lon": lon,
                "precision": "jibun",
            }
        )
        tx_rows.append(
            {
                "location_id": i,
                "housing_type": "apartment",
                "deal": "jeonse",
                "amount_manwon": 40_000,
                "monthly_rent_manwon": 0,
                "area_m2": 59.5,
                "floor": 7,
                "building_name": f"역삼단지 {i}",
                "build_year": 2018,
                "contract_date": "2026-10-15",
            }
        )
    # Un-geocoded row that HousingDBRepository must skip cleanly
    location_rows.append(
        {
            "id": 99,
            "sigungu": "서울특별시 강남구 역삼동",
            "jibun": "999",
            "road": "미매칭로",
            "lat": float("nan"),
            "lon": float("nan"),
            "precision": "none",
        }
    )
    tx_rows.append(
        {
            "location_id": 99,
            "housing_type": "apartment",
            "deal": "jeonse",
            "amount_manwon": 30_000,
            "monthly_rent_manwon": 0,
            "area_m2": 59.5,
            "floor": 3,
            "building_name": "미매칭아파트",
            "build_year": 2015,
            "contract_date": "2026-10-01",
        }
    )
    write_db(str(db_path), pd.DataFrame(location_rows), pd.DataFrame(tx_rows))
    return db_path


def _rect_poly(min_lon: float, max_lon: float) -> dict[str, Any]:
    return {
        "type": "Polygon",
        "coordinates": [
            [
                [min_lon, 37.49],
                [max_lon, 37.49],
                [max_lon, 37.51],
                [min_lon, 37.51],
                [min_lon, 37.49],
            ]
        ],
    }


def _poll_until_settled(runtime: OptiHomeRuntime, state: WizardState) -> WizardState:
    deadline = time.monotonic() + 3.0
    while state.relaxation_status is RelaxationStatus.RUNNING and time.monotonic() < deadline:
        time.sleep(0.01)
        state = runtime.poll_relaxation(state)
    return state


def test_headless_runtime_full_multi_turn_search_relaxation_inspection_and_reset(
    tmp_path: Path,
) -> None:
    db_path = _build_temp_housing_db(tmp_path / "housing.sqlite")
    cache_path = tmp_path / "runtime_cache.sqlite"
    geo = GeocodedLocation(
        query="서울특별시 강남구 테헤란로 152",
        lat=37.50002,
        lon=127.03654,
        road_address="서울특별시 강남구 테헤란로 152",
    )
    work_30 = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    work_10 = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=10,
        priority=Priority.REQUIRED,
    )
    bad_dest = CommuteConstraint(
        label="Work",
        destination_query="존재하지않는장소",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )

    geocoder = _CountingGeocoder({"서울특별시 강남구 테헤란로 152": geo})
    isochrone = _CountingIsochroneProvider(
        {
            (37.50002, 127.03654, 10): _rect_poly(127.014, 127.016),  # 1 candidate
            (37.50002, 127.03654, 25): _rect_poly(127.014, 127.028),  # 4 candidates (+3)
            (37.50002, 127.03654, 30): _rect_poly(127.014, 127.065),  # 12 candidates (tooMany)
        }
    )
    llm = _ScriptedLLM(
        updates=[
            ConstraintUpdate(commute_constraints=(bad_dest,), budget_max_deposit=50_000),
            ConstraintUpdate(commute_constraints=(work_30,)),
            ConstraintUpdate(
                commute_constraints=(work_10,),
                housing_types=(HousingType.APARTMENT,),
                deals=(Deal.JEONSE,),
            ),
        ],
        feedbacks=[RelaxationFeedback(accept_relaxed=True)],
    )
    classifier = _ScriptedClassifier(
        decisions=[
            RelaxationDecision(
                action=RelaxationAction.EXPAND_COMMUTE,
                mode=RelaxationMode.PROPOSE,
            )
        ]
    )
    assessor = _CountingNeighborhoodAssessor()

    with OptiHomeRuntime(
        cache_path=cache_path,
        housing_db_path=db_path,
        geocoder=geocoder,
        isochrone_provider=isochrone,
        llm=llm,
        classifier=classifier,
        neighborhood_assessor=assessor,
    ) as runtime:
        state = runtime.initial_state()
        initial_run_id = state.run_id
        assert initial_run_id
        assert state.step_number == 1

        # Empty input validation preserves run_id
        empty_err = runtime.handle_reply(state, "   ")
        assert empty_err.error_message is not None
        assert empty_err.run_id == initial_run_id

        # DestinationNotFoundError recovery preserves run_id and non-commute criteria
        geo_err = runtime.handle_reply(state, "존재하지않는장소 30m, 5억")
        assert geo_err.error_message is not None
        assert geo_err.criteria.budget.max_deposit == 50_000
        assert geo_err.run_id == initial_run_id

        # Turn 1: broad commute yields 12 candidates -> TOO_MANY
        state = runtime.handle_reply(geo_err, "Work at 테헤란로 152 within 30m")
        assert state.resolved_outcome is SearchOutcome.TOO_MANY
        assert state.last_result is not None
        assert len(state.last_result.candidates) == 12
        assert state.run_id == initial_run_id

        # Turn 2: tight 10m commute yields 1 candidate -> TOO_FEW + background relaxation
        state = runtime.handle_reply(state, "Actually 10 minutes, apartment jeonse")
        assert state.resolved_outcome is SearchOutcome.TOO_FEW
        assert state.relaxation_status is RelaxationStatus.RUNNING
        assert state.last_result is not None
        assert len(state.last_result.candidates) == 1
        assert state.run_id == initial_run_id

        state = _poll_until_settled(runtime, state)
        assert state.relaxation_status is RelaxationStatus.READY
        assert state.pending_relaxation is not None
        assert state.pending_relaxation.additional_candidates == 3
        assert len(state.pending_relaxation.result.candidates) == 4
        assert state.last_result is not None
        assert len(state.last_result.candidates) == 1
        assert state.run_id == initial_run_id

        # Turn 3: accept proposed relaxation -> TARGET_REACHED
        state = runtime.handle_reply(state, "Accept the 25 minute commute")
        assert state.resolved_outcome is SearchOutcome.TARGET_REACHED
        assert state.last_result is not None
        assert len(state.last_result.candidates) == 4
        assert state.run_id == initial_run_id

        # Neighborhood inspection and assessment flow through the same runtime and shared cache
        chosen = state.last_result.candidates[0]
        chosen_key = candidate_key(chosen)
        state = runtime.select_candidate(state, chosen_key)
        assert state.selected_candidate_key == chosen_key
        assert state.neighborhood_assessment.status is NeighborhoodAssessmentStatus.IDLE
        inspection = runtime.inspect_candidate(state)
        assert inspection is not None
        assert inspection.candidate == chosen
        assert len(assessor.calls) == 0

        state = runtime.assess_neighborhood(state)
        assert state.neighborhood_assessment.status is NeighborhoodAssessmentStatus.READY
        assessment = state.neighborhood_assessment.assessment
        assert assessment is not None
        assert "역삼동" in assessment.summary
        assert len(assessor.calls) == 1

        # Closing and re-selecting resets UI state cleanly, then re-assessment hits SqliteApiCache
        state = runtime.select_candidate(state, None)
        assert state.selected_candidate_key is None
        assert state.neighborhood_assessment == NeighborhoodAssessmentState()
        state = runtime.select_candidate(state, chosen_key)
        assert state.neighborhood_assessment.status is NeighborhoodAssessmentStatus.IDLE
        state = runtime.assess_neighborhood(state)
        assert state.neighborhood_assessment.assessment == assessment
        assert len(assessor.calls) == 1

        # "Start over" resets state, clears inspection, and rotates run_id
        reset_state = runtime.reset_session(state)
        assert reset_state.step_number == 1
        assert reset_state.last_result is None
        assert reset_state.resolved_outcome is None
        assert reset_state.criteria.commute_constraints == ()
        assert reset_state.selected_candidate_key is None
        assert reset_state.neighborhood_assessment == NeighborhoodAssessmentState()
        assert reset_state.run_id
        assert reset_state.run_id != initial_run_id


def test_reset_session_while_relaxation_running_cancels_job_and_rotates_run_id(
    tmp_path: Path,
) -> None:
    started = threading.Event()
    gate = threading.Event()
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=15,
        priority=Priority.REQUIRED,
    )
    geo = GeocodedLocation(
        query="서울특별시 강남구 테헤란로 152",
        lat=37.50002,
        lon=127.03654,
        road_address="서울특별시 강남구 테헤란로 152",
    )

    with OptiHomeRuntime(
        cache_path=tmp_path / "reset_cache.sqlite",
        geocoder=_CountingGeocoder({"서울특별시 강남구 테헤란로 152": geo}),
        isochrone_provider=_CountingIsochroneProvider({(37.50002, 127.03654, 15): _ISO}),
        housing_repo=_StaticHousingRepo(_sample_transactions(1)),
        llm=_ScriptedLLM(updates=[ConstraintUpdate(commute_constraints=(work,))]),
        classifier=_ScriptedClassifier(started_event=started, gate=gate),
        neighborhood_assessor=_CountingNeighborhoodAssessor(),
    ) as runtime:
        state = runtime.handle_reply(runtime.initial_state(), "Work at 테헤란로 152 within 15m")
        assert state.relaxation_status is RelaxationStatus.RUNNING
        assert started.wait(timeout=3.0)

        reset_state = runtime.reset_session(state)
        gate.set()

        assert reset_state.run_id != state.run_id
        assert reset_state.relaxation_status is RelaxationStatus.IDLE
        assert reset_state.step_number == 1
        # Cancelled old job cannot produce a READY result if polled afterwards
        old_polled = runtime.poll_relaxation(state)
        assert old_polled is state


def test_runtime_defaults_construct_concrete_adapters_with_isolated_storage(
    tmp_path: Path,
) -> None:
    db_path = _build_temp_housing_db(tmp_path / "housing.sqlite")
    cache_path = tmp_path / "default_cache.sqlite"

    with OptiHomeRuntime(cache_path=cache_path, housing_db_path=db_path) as runtime:
        assert isinstance(runtime.geocoder, CachedGeocoder)
        assert isinstance(runtime.isochrone_provider, CachedIsochroneProvider)
        assert isinstance(runtime.travel_time_provider, CachedTravelTimeProvider)
        assert isinstance(runtime.neighborhood_assessor, CachedNeighborhoodAssessor)
        assert isinstance(runtime.housing_repo, HousingDBRepository)
        assert isinstance(runtime.llm, StructuredLLMClient)
        assert isinstance(runtime.classifier, JevClassifier)
        assert isinstance(runtime.search_service, SearchService)
        assert isinstance(runtime.wizard_controller, WizardController)
        assert runtime.geocoder.cache is runtime.api_cache
        assert runtime.isochrone_provider.cache is runtime.api_cache
        assert runtime.travel_time_provider.cache is runtime.api_cache
        assert runtime.neighborhood_assessor.cache is runtime.api_cache


def test_runtime_rejects_cached_adapter_wired_to_different_sqlite_cache(
    tmp_path: Path,
) -> None:
    shared_cache = SqliteApiCache(tmp_path / "shared.sqlite")
    separate_cache = SqliteApiCache(tmp_path / "other.sqlite")
    foreign_geocoder = CachedGeocoder(inner=_CountingGeocoder({}), cache=separate_cache)

    with pytest.raises(ValueError, match="CachedGeocoder"):
        OptiHomeRuntime(
            api_cache=shared_cache,
            geocoder=foreign_geocoder,
            housing_repo=_StaticHousingRepo([]),
            llm=_ScriptedLLM(),
            classifier=_ScriptedClassifier(),
            neighborhood_assessor=_CountingNeighborhoodAssessor(),
        )


def test_runtime_initial_state_rejects_blank_run_id(tmp_path: Path) -> None:
    with (
        OptiHomeRuntime(
            cache_path=tmp_path / "run_id_cache.sqlite",
            geocoder=_CountingGeocoder({}),
            isochrone_provider=_CountingIsochroneProvider({}),
            housing_repo=_StaticHousingRepo([]),
            llm=_ScriptedLLM(),
            classifier=_ScriptedClassifier(),
            neighborhood_assessor=_CountingNeighborhoodAssessor(),
        ) as runtime,
        pytest.raises(ValueError, match="run_id"),
    ):
        runtime.initial_state(run_id="   ")


def test_runtime_candidate_selection_and_error_retry_and_unavailable(tmp_path: Path) -> None:
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    geo = GeocodedLocation(
        query="서울특별시 강남구 테헤란로 152",
        lat=37.50002,
        lon=127.03654,
        road_address="서울특별시 강남구 테헤란로 152",
    )
    recovered = NeighborhoodAssessment(
        summary="Recovered assessment after transient outage.",
        highlights=("Near subway",),
        concerns=("Street noise",),
    )
    assessor = _CountingNeighborhoodAssessor(
        results=[
            NeighborhoodAssessmentError("Gemini rate limit"),
            recovered,
            None,
        ]
    )

    with OptiHomeRuntime(
        cache_path=tmp_path / "inspection_cache.sqlite",
        geocoder=_CountingGeocoder({"서울특별시 강남구 테헤란로 152": geo}),
        isochrone_provider=_CountingIsochroneProvider({(37.50002, 127.03654, 30): _ISO}),
        housing_repo=_StaticHousingRepo(_sample_transactions(4)),
        llm=_ScriptedLLM(updates=[ConstraintUpdate(commute_constraints=(work,))]),
        classifier=_ScriptedClassifier(),
        neighborhood_assessor=assessor,
    ) as runtime:
        state = runtime.initial_state()
        assert runtime.inspect_candidate(state) is None
        with pytest.raises(ValueError, match="selected"):
            runtime.assess_neighborhood(state)

        state = runtime.handle_reply(state, "Work at 테헤란로 152 within 30m")
        assert state.last_result is not None
        first_key = candidate_key(state.last_result.candidates[0])
        second_key = candidate_key(state.last_result.candidates[1])

        with pytest.raises(ValueError, match="not present"):
            runtime.select_candidate(state, (9999, HousingType.VILLA, Deal.SALE))

        # Select first candidate -> IDLE, no assessor call
        state = runtime.select_candidate(state, first_key)
        assert assessor.calls == []

        # Failure is captured cleanly and not cached
        failed_state = runtime.assess_neighborhood(state)
        assert failed_state.neighborhood_assessment == NeighborhoodAssessmentState(
            status=NeighborhoodAssessmentStatus.FAILED,
            assessment=None,
            error="Gemini rate limit",
        )
        assert len(assessor.calls) == 1

        # Re-selecting the exact same key is idempotent (preserves current display state)
        assert runtime.select_candidate(failed_state, first_key) is failed_state

        # Retry succeeds and caches the recovered assessment
        ready_state = runtime.assess_neighborhood(failed_state)
        assert ready_state.neighborhood_assessment == NeighborhoodAssessmentState(
            status=NeighborhoodAssessmentStatus.READY,
            assessment=recovered,
            error=None,
        )
        assert len(assessor.calls) == 2

        # Switching to a second candidate resets assessment back to IDLE; None -> UNAVAILABLE
        second_state = runtime.select_candidate(ready_state, second_key)
        assert second_state.neighborhood_assessment == NeighborhoodAssessmentState()
        unavailable_state = runtime.assess_neighborhood(second_state)
        assert unavailable_state.neighborhood_assessment == NeighborhoodAssessmentState(
            status=NeighborhoodAssessmentStatus.UNAVAILABLE,
            assessment=None,
            error=None,
        )
        assert len(assessor.calls) == 3

        # Returning to first candidate still hits SqliteApiCache without invoking inner assessor
        reselected_first = runtime.select_candidate(unavailable_state, first_key)
        cached_first = runtime.assess_neighborhood(reselected_first)
        assert cached_first.neighborhood_assessment.assessment == recovered
        assert len(assessor.calls) == 3


def test_runtime_invalidates_assessment_when_relaxation_updates_criteria(
    tmp_path: Path,
) -> None:
    db_path = _build_temp_housing_db(tmp_path / "housing.sqlite")
    geo = GeocodedLocation(
        query="서울특별시 강남구 테헤란로 152",
        lat=37.50002,
        lon=127.03654,
        road_address="서울특별시 강남구 테헤란로 152",
    )
    work_10 = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=10,
        priority=Priority.REQUIRED,
    )
    gate = threading.Event()
    started = threading.Event()
    assessor = _CountingNeighborhoodAssessor()

    with OptiHomeRuntime(
        cache_path=tmp_path / "relax_invalid_cache.sqlite",
        housing_db_path=db_path,
        geocoder=_CountingGeocoder({"서울특별시 강남구 테헤란로 152": geo}),
        isochrone_provider=_CountingIsochroneProvider(
            {
                (37.50002, 127.03654, 10): _rect_poly(127.014, 127.016),  # 1 candidate (id=1)
                (37.50002, 127.03654, 25): _rect_poly(127.014, 127.028),  # 4 candidates (ids 1..4)
            }
        ),
        llm=_ScriptedLLM(updates=[ConstraintUpdate(commute_constraints=(work_10,))]),
        classifier=_ScriptedClassifier(
            decisions=[
                RelaxationDecision(
                    action=RelaxationAction.EXPAND_COMMUTE,
                    mode=RelaxationMode.AUTO_APPLY,
                )
            ],
            started_event=started,
            gate=gate,
        ),
        neighborhood_assessor=assessor,
    ) as runtime:
        state = runtime.handle_reply(runtime.initial_state(), "Work within 10m")
        assert state.relaxation_status is RelaxationStatus.RUNNING
        assert started.wait(timeout=3.0)
        assert state.last_result is not None
        chosen_key = candidate_key(state.last_result.candidates[0])
        state = runtime.select_candidate(state, chosen_key)
        state = runtime.assess_neighborhood(state)
        assert state.neighborhood_assessment.status is NeighborhoodAssessmentStatus.READY

        # Let background relaxation complete with AUTO_APPLY (criteria changes 10m -> 25m)
        gate.set()
        settled = _poll_until_settled(runtime, state)
        assert settled.relaxation_status is RelaxationStatus.READY
        # Candidate 1 is still in results, so selection stays valid,
        # but criteria changed so stale neighborhood assessment must be cleared to IDLE.
        assert settled.selected_candidate_key == chosen_key
        assert settled.neighborhood_assessment == NeighborhoodAssessmentState()


