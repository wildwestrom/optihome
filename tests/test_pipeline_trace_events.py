"""Headless TDD & integration tests for AI, routing, and search pipeline JSONL trace events."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Self

import pandas as pd
import pytest
from _llm_wire_helpers import constraint_update_payload, relaxation_feedback_payload
from housing import write_db

from optihome.adapters import (
    CachedGeocoder,
    CachedIsochroneProvider,
    FallbackGeocoder,
    GeminiLLMClient,
    HousingDBRepository,
    JevClassifier,
    NaverGeocoder,
    SqliteApiCache,
    TravelTimeGeocoder,
    TravelTimeIsochroneProvider,
)
from optihome.app.run_logger import InMemoryRunLogSink, RunLogger
from optihome.app.runtime import OptiHomeRuntime
from optihome.app.search import DestinationNotFoundError, SearchService
from optihome.app.wizard import WizardController, WizardState
from optihome.domain import (
    Budget,
    CommuteConstraint,
    ConstraintUpdate,
    Deal,
    GeocodedLocation,
    HousingType,
    Precision,
    Priority,
    QuestionTopic,
    RelaxationAction,
    RelaxationDecision,
    RelaxationFeedback,
    RelaxationMode,
    RelaxationStatus,
    ResolvedCommuteConstraint,
    RunContext,
    SearchCriteria,
    SearchOutcome,
    SearchResult,
    serialize_domain,
)
from optihome.ports import ClassificationError, LLMError


def _sample_candidates(count: int) -> list[Any]:
    from optihome.domain import Candidate

    return [
        Candidate(
            location_id=i,
            housing_type=HousingType.APARTMENT,
            deal=Deal.JEONSE,
            precision=Precision.JIBUN,
            transaction_count=2,
            lat=37.50,
            lon=127.02 + i * 0.002,
            address=f"서울특별시 강남구 역삼동 {100 + i}",
            building_name=f"테스트단지 {i}",
            latest_amount_manwon=35_000,
            latest_monthly_rent_manwon=0,
            latest_floor_space=59.5,
            latest_contract_date="2026-10-15",
        )
        for i in range(1, count + 1)
    ]


class _StubSearchRunner:
    def __init__(self, candidate_count: int) -> None:
        self._candidate_count = candidate_count

    def search(self, criteria: SearchCriteria) -> SearchResult:
        cands = _sample_candidates(self._candidate_count)
        return SearchResult(
            resolved_constraints=tuple(
                ResolvedCommuteConstraint(
                    constraint=c,
                    destination=GeocodedLocation(
                        query=c.destination_query,
                        lat=37.50,
                        lon=127.03,
                        road_address=c.destination_query,
                    ),
                    isochrone_geojson={"type": "Polygon", "coordinates": []},
                )
                for c in criteria.commute_constraints
            ),
            required_intersection_geojson={"type": "Polygon", "coordinates": []},
            candidates=cands,
            outcome=SearchOutcome.TOO_MANY if self._candidate_count > 10 else SearchOutcome.TARGET_REACHED,
            total_matching_transactions=self._candidate_count * 2,
        )


class _StubClassifier:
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
        return RelaxationDecision(action=available_actions[0], mode=RelaxationMode.PROPOSE)


def test_llm_call_trace_records_payload_raw_parsed_dropped_and_errors() -> None:
    sink = InMemoryRunLogSink()
    logger = RunLogger(sink=sink)

    parse_json_with_dropped = json.dumps(
        constraint_update_payload(
            commute_constraints=[
                {
                    "label": "Blank",
                    "destination_query": "   ",
                    "max_travel_minutes": 30,
                    "priority": "required",
                    "transport_mode": "public_transport",
                }
            ],
            budget_max_deposit=-500,
        )
    )
    responses = iter(
        [
            parse_json_with_dropped,
            "  Where do you need to commute to?  ",
            "{invalid-json-response",
        ]
    )

    class _FakeGemini:
        def __init__(self) -> None:
            self.models = SimpleNamespace(
                generate_content=lambda **_kw: SimpleNamespace(text=next(responses))
            )

    llm = GeminiLLMClient(client_factory=lambda: _FakeGemini())
    controller = WizardController(
        search_service=_StubSearchRunner(15),
        llm=llm,
        classifier=_StubClassifier(),
        run_logger=logger,
    )

    # 1. Success turn without required commute emits constraint parsing + prompt generation llm_call events
    s0 = WizardController.initial_state(run_id="run-llm-trace")
    s1 = controller.handle_reply(s0, "전세 보증금 알아보려구요")
    assert s1.current_topic is QuestionTopic.COMMUTE
    assert s1.current_prompt == "Where do you need to commute to?"

    llm_events = [r for r in sink.records(run_id="run-llm-trace") if r["event"] == "llm_call"]
    assert len(llm_events) == 2

    parse_evt, prompt_evt = llm_events
    assert parse_evt["step"] == 1
    assert isinstance(parse_evt["duration_ms"], float) and parse_evt["duration_ms"] >= 0.0
    assert parse_evt["payload"]["operation"] == "constraint parsing"
    assert parse_evt["payload"]["model"] == llm.model
    assert parse_evt["payload"]["prompt_payload"]["user_reply"] == "전세 보증금 알아보려구요"
    assert parse_evt["payload"]["prompt_payload"]["current_topic"] == "commute"
    assert parse_evt["payload"]["raw_text"] == parse_json_with_dropped
    assert parse_evt["payload"]["parsed_output"]["budget_max_deposit"] == -500
    assert parse_evt["payload"]["dropped_fields"] == [
        {
            "field": "commute_constraints[0]",
            "raw_value": {
                "label": "Blank",
                "destination_query": "   ",
                "max_travel_minutes": 30,
                "priority": "required",
                "transport_mode": "public_transport",
            },
            "reason": "blank_destination_query",
        },
        {
            "field": "budget_max_deposit",
            "raw_value": -500,
            "reason": "non_positive_bound",
        },
    ]
    assert parse_evt["payload"]["error"] is None

    assert prompt_evt["step"] == 1
    assert prompt_evt["payload"]["operation"] == "prompt generation"
    assert prompt_evt["payload"]["raw_text"] == "  Where do you need to commute to?  "
    assert prompt_evt["payload"]["parsed_output"] == "Where do you need to commute to?"
    assert prompt_evt["payload"]["error"] is None

    # 2. Invalid JSON raises LLMError AND records failed llm_call with raw text & prompt payload
    sink.clear()
    with pytest.raises(LLMError):
        controller.handle_reply(s1, "강남역 30분")

    err_llm_events = [r for r in sink.records(run_id="run-llm-trace") if r["event"] == "llm_call"]
    assert len(err_llm_events) == 1
    failed = err_llm_events[0]
    assert failed["step"] == 2
    assert failed["payload"]["operation"] == "constraint parsing"
    assert failed["payload"]["model"] == llm.model
    assert failed["payload"]["raw_text"] == "{invalid-json-response"
    assert failed["payload"]["parsed_output"] is None
    assert failed["payload"]["prompt_payload"]["user_reply"] == "강남역 30분"
    assert failed["payload"]["error"] is not None
    assert failed["payload"]["error"]["error_type"] == "LLMError"
    assert failed["payload"]["error"]["cause_type"] == "GeminiError"
    assert failed["payload"]["error"]["run_id"] == "run-llm-trace"
    assert failed["payload"]["error"]["step_number"] == 2
    assert "ValidationError" in failed["payload"]["error"]["traceback"]

    # 3. Non-diagnostic LLMClient raising transport exception still records llm_call with error
    sink.clear()

    class _CrashingLLM:
        model = "stub-llm"

        def parse_constraints(self, *_args: Any, **_kwargs: Any) -> ConstraintUpdate:
            raise RuntimeError("API gateway timeout")

        def parse_relaxation_reply(self, *_args: Any, **_kwargs: Any) -> RelaxationFeedback:
            return RelaxationFeedback()

        def generate_prompt(self, **_kwargs: Any) -> str:
            return "ok"

    crash_controller = WizardController(
        search_service=_StubSearchRunner(15),
        llm=_CrashingLLM(),
        classifier=_StubClassifier(),
        run_logger=logger,
    )
    with pytest.raises(RuntimeError, match="API gateway timeout"):
        crash_controller.handle_reply(s0, "강남역 30분")

    crash_events = sink.records(run_id="run-llm-trace")
    assert len(crash_events) == 1
    assert crash_events[0]["event"] == "llm_call"
    assert crash_events[0]["payload"]["model"] == "stub-llm"
    assert crash_events[0]["payload"]["error"]["error_type"] == "RuntimeError"
    assert crash_events[0]["payload"]["error"]["message"] == "API gateway timeout"
    assert crash_events[0]["payload"]["error"]["run_id"] == "run-llm-trace"
    assert crash_events[0]["payload"]["error"]["step_number"] == 1


def test_classifier_call_trace_records_input_summary_probabilities_confidence_and_errors() -> None:
    sink = InMemoryRunLogSink()
    logger = RunLogger(sink=sink)

    class _ScriptedLLM:
        def parse_constraints(self, *_args: Any, **_kwargs: Any) -> ConstraintUpdate:
            return ConstraintUpdate(
                commute_constraints=(
                    CommuteConstraint(
                        label="Work",
                        destination_query="강남역",
                        max_travel_minutes=30,
                        priority=Priority.REQUIRED,
                    ),
                )
            )

        def parse_relaxation_reply(self, *_args: Any, **_kwargs: Any) -> RelaxationFeedback:
            return RelaxationFeedback()

        def generate_prompt(self, **_kwargs: Any) -> str:
            return "What is your budget?"

    class _FakeChoiceClient:
        def __init__(self, choices: Mapping[str, Any]) -> None:
            self._choices = dict(choices)

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def system_one(self, *, state: Any, questions: Any, model: str | None = None) -> Any:
            _ = state, questions, model
            return SimpleNamespace(choices=self._choices)

    ticks = iter([1.0, 1.045])
    classifier = JevClassifier(
        client_factory=lambda: _FakeChoiceClient(
            {
                "next_topic": SimpleNamespace(
                    choice="budget",
                    confidence=0.78,
                    probabilities={
                        "budget": 0.78,
                        "deal": 0.12,
                        "housing_type": 0.06,
                        "floor_space": 0.03,
                        "extra_commute": 0.01,
                    },
                )
            }
        ),
        clock=lambda: next(ticks),
    )

    controller = WizardController(
        search_service=_StubSearchRunner(15),
        llm=_ScriptedLLM(),
        classifier=classifier,
        run_logger=logger,
    )
    s0 = WizardController.initial_state(run_id="run-cls-trace")
    s1 = controller.handle_reply(s0, "강남역 30분 이내로 출근해요")
    assert s1.current_topic is QuestionTopic.BUDGET

    cls_events = [r for r in sink.records(run_id="run-cls-trace") if r["event"] == "classifier_call"]
    assert len(cls_events) == 1
    evt = cls_events[0]
    assert evt["step"] == 1
    assert evt["duration_ms"] == 45.0
    assert evt["payload"]["operation"] == "choose_next_topic"
    assert evt["payload"]["model"] == classifier.model
    assert evt["payload"]["input_summary"] == {
        "candidate_count": 15,
        "criteria": serialize_domain(s1.criteria),
        "last_user_text": "강남역 30분 이내로 출근해요",
    }
    assert evt["payload"]["choices"]["next_topic"] == {
        "question": "next_topic",
        "choice": "budget",
        "confidence": 0.78,
        "probabilities": {
            "budget": 0.78,
            "deal": 0.12,
            "extra_commute": 0.01,
            "floor_space": 0.03,
            "housing_type": 0.06,
        },
    }
    assert evt["payload"]["error"] is None

    # Out-of-range topic failure still logs classifier_call with probabilities and ErrorDiagnostics
    sink.clear()
    bad_classifier = JevClassifier(
        client_factory=lambda: _FakeChoiceClient(
            {
                "next_topic": SimpleNamespace(
                    choice="commute",
                    confidence=0.91,
                    probabilities={"commute": 0.91, "budget": 0.09},
                )
            }
        )
    )
    bad_controller = WizardController(
        search_service=_StubSearchRunner(15),
        llm=_ScriptedLLM(),
        classifier=bad_classifier,
        run_logger=logger,
    )
    with pytest.raises(ClassificationError):
        bad_controller.handle_reply(s0, "강남역 30분")

    failed_cls = [r for r in sink.records(run_id="run-cls-trace") if r["event"] == "classifier_call"]
    assert len(failed_cls) == 1
    assert failed_cls[0]["payload"]["choices"]["next_topic"]["probabilities"] == {
        "budget": 0.09,
        "commute": 0.91,
    }
    assert failed_cls[0]["payload"]["error"]["error_type"] == "ClassificationError"
    assert failed_cls[0]["payload"]["error"]["run_id"] == "run-cls-trace"
    assert failed_cls[0]["payload"]["error"]["step_number"] == 1


def _build_funnel_housing_db(db_path: Path) -> Path:
    locations = pd.DataFrame(
        [
            {"id": 1, "sigungu": "서울특별시 강남구 역삼동", "jibun": "1", "road": "테헤란로 1", "lat": 37.501, "lon": 127.02, "precision": "jibun"},
            {"id": 2, "sigungu": "서울특별시 강남구 역삼동", "jibun": "2", "road": "테헤란로 2", "lat": 37.502, "lon": 127.02, "precision": "jibun"},
            {"id": 3, "sigungu": "서울특별시 강남구 역삼동", "jibun": "3", "road": "테헤란로 3", "lat": 37.503, "lon": 127.02, "precision": "jibun"},
            {"id": 4, "sigungu": "서울특별시 강남구 역삼동", "jibun": "4", "road": "테헤란로 4", "lat": 37.504, "lon": 127.02, "precision": "jibun"},
            {"id": 5, "sigungu": "서울특별시 강남구 역삼동", "jibun": "5", "road": "테헤란로 5", "lat": 37.505, "lon": 127.02, "precision": "jibun"},
            # Un-geocoded row inside bounding box -> excluded_precision_none
            {"id": 6, "sigungu": "서울특별시 강남구 역삼동", "jibun": "6", "road": "테헤란로 6", "lat": 37.506, "lon": 127.02, "precision": "none"},
        ]
    )
    transactions = pd.DataFrame(
        [
            {"location_id": 1, "housing_type": "apartment", "deal": "jeonse", "amount_manwon": 35_000, "monthly_rent_manwon": 0, "area_m2": 60.0, "floor": 5, "building_name": "A1", "build_year": 2020, "contract_date": "2026-10-15"},
            {"location_id": 2, "housing_type": "villa", "deal": "jeonse", "amount_manwon": 25_000, "monthly_rent_manwon": 0, "area_m2": 60.0, "floor": 3, "building_name": "V1", "build_year": 2019, "contract_date": "2026-10-14"},
            {"location_id": 3, "housing_type": "apartment", "deal": "sale", "amount_manwon": 80_000, "monthly_rent_manwon": 0, "area_m2": 84.0, "floor": 7, "building_name": "A2", "build_year": 2018, "contract_date": "2026-10-13"},
            {"location_id": 4, "housing_type": "apartment", "deal": "jeonse", "amount_manwon": 65_000, "monthly_rent_manwon": 0, "area_m2": 84.0, "floor": 8, "building_name": "A3", "build_year": 2017, "contract_date": "2026-10-12"},
            {"location_id": 5, "housing_type": "officetel", "deal": "wolse", "amount_manwon": 5_000, "monthly_rent_manwon": 120, "area_m2": 24.0, "floor": 4, "building_name": "O1", "build_year": 2021, "contract_date": "2026-10-11"},
            {"location_id": 6, "housing_type": "apartment", "deal": "jeonse", "amount_manwon": 30_000, "monthly_rent_manwon": 0, "area_m2": 59.0, "floor": 2, "building_name": "Ungeocoded", "build_year": 2020, "contract_date": "2026-10-10"},
        ]
    )
    write_db(str(db_path), locations, transactions)
    return db_path


def test_geocode_isochrone_and_search_completed_traces_cover_fallback_cache_funnel_and_disjoint(
    tmp_path: Path,
) -> None:
    db_path = _build_funnel_housing_db(tmp_path / "funnel.sqlite")
    cache = SqliteApiCache(tmp_path / "search_cache.sqlite")
    sink = InMemoryRunLogSink()
    logger = RunLogger(sink=sink)

    def naver_http(url: str, _headers: dict[str, str]) -> dict[str, Any]:
        if "Teheran" in url:
            return {
                "status": "OK",
                "addresses": [
                    {
                        "roadAddress": "서울특별시 강남구 테헤란로 152",
                        "jibunAddress": "서울특별시 강남구 역삼동 737",
                        "x": "127.02",
                        "y": "37.50",
                    }
                ],
            }
        return {"status": "OK", "addresses": []}

    class _FakeTTGeo:
        def geocoding(self, *, query: str, within_countries: list[str], limit: int) -> dict[str, Any]:
            _ = within_countries, limit
            if query == "Gangnam Gym":
                return {
                    "type": "FeatureCollection",
                    "features": [
                        {
                            "type": "Feature",
                            "geometry": {"type": "Point", "coordinates": [127.03, 37.51]},
                            "properties": {"label": "Gangnam Gym, Seoul"},
                        }
                    ],
                }
            if query == "West":
                return {
                    "type": "FeatureCollection",
                    "features": [
                        {
                            "type": "Feature",
                            "geometry": {"type": "Point", "coordinates": [126.85, 37.50]},
                            "properties": {"label": "West"},
                        }
                    ],
                }
            if query == "East":
                return {
                    "type": "FeatureCollection",
                    "features": [
                        {
                            "type": "Feature",
                            "geometry": {"type": "Point", "coordinates": [127.15, 37.50]},
                            "properties": {"label": "East"},
                        }
                    ],
                }
            return {"type": "FeatureCollection", "features": []}

    main_poly = {
        "type": "Polygon",
        "coordinates": [
            [[127.0, 37.49], [127.05, 37.49], [127.05, 37.52], [127.0, 37.52], [127.0, 37.49]]
        ],
    }
    gym_poly = {
        "type": "Polygon",
        "coordinates": [
            [[127.01, 37.495], [127.04, 37.495], [127.04, 37.515], [127.01, 37.515], [127.01, 37.495]]
        ],
    }
    west_poly = {
        "type": "Polygon",
        "coordinates": [
            [[126.8, 37.49], [126.9, 37.49], [126.9, 37.51], [126.8, 37.51], [126.8, 37.49]]
        ],
    }
    east_poly = {
        "type": "Polygon",
        "coordinates": [
            [[127.1, 37.49], [127.2, 37.49], [127.2, 37.51], [127.1, 37.51], [127.1, 37.49]]
        ],
    }

    class _FakeTTIso:
        def time_map_geojson(self, *, arrival_searches: list[Any], **_kw: Any) -> dict[str, Any]:
            lng = round(arrival_searches[0].coords.lng, 2)
            if lng == 127.02:
                geom = main_poly
            elif lng == 127.03:
                geom = gym_poly
            elif lng == 126.85:
                geom = west_poly
            else:
                geom = east_poly
            return {"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": geom}]}

    geocoder = CachedGeocoder(
        inner=FallbackGeocoder(
            (
                NaverGeocoder(client_id="id", client_secret="sec", http_get=naver_http),
                TravelTimeGeocoder(client_factory=lambda: _FakeTTGeo()),
            )
        ),
        cache=cache,
    )
    isochrone = CachedIsochroneProvider(
        inner=TravelTimeIsochroneProvider(client_factory=lambda: _FakeTTIso()),
        cache=cache,
    )
    service = SearchService(
        geocoder=geocoder,
        isochrone_provider=isochrone,
        housing_repo=HousingDBRepository(db_path=db_path),
        run_logger=logger,
    )

    criteria = SearchCriteria(
        commute_constraints=(
            CommuteConstraint(
                label="Work",
                destination_query="Teheran",
                max_travel_minutes=20,
                priority=Priority.REQUIRED,
            ),
            CommuteConstraint(
                label="Gym",
                destination_query="Gangnam Gym",
                max_travel_minutes=15,
                priority=Priority.PREFERRED,
            ),
        ),
        budget=Budget(max_deposit=40_000),
        housing_types=(HousingType.APARTMENT,),
        deals=(Deal.JEONSE,),
        min_floor_space=50.0,
    )

    # 1. Cold run: primary + fallback geocode, isochrone summaries, full funnel
    ctx1 = RunContext(run_id="run-search-1", step_number=1)
    res1 = service.search_with_context(criteria, run_context=ctx1)
    assert len(res1.candidates) == 1
    assert res1.outcome is SearchOutcome.TOO_FEW

    recs1 = sink.records(run_id="run-search-1")
    assert [r["event"] for r in recs1] == [
        "geocode",
        "isochrone",
        "geocode",
        "isochrone",
        "search_completed",
    ]
    assert all("coordinates" not in line for line in sink.lines(run_id="run-search-1"))

    g_primary, iso_work, g_fallback, iso_gym, search_evt = recs1
    for evt in recs1:
        assert isinstance(evt["duration_ms"], float) and evt["duration_ms"] >= 0.0
    assert g_primary["payload"]["query"] == "Teheran"
    assert g_primary["payload"]["provider"] == "naver"
    assert g_primary["payload"]["provider_role"] == "primary"
    assert g_primary["payload"]["cache_hit"] is False
    assert g_primary["payload"]["found"] is True
    assert g_primary["payload"]["lat"] == pytest.approx(37.5)
    assert g_primary["payload"]["lon"] == pytest.approx(127.02)

    assert g_fallback["payload"]["query"] == "Gangnam Gym"
    assert g_fallback["payload"]["provider"] == "traveltime"
    assert g_fallback["payload"]["provider_role"] == "fallback"
    assert g_fallback["payload"]["cache_hit"] is False
    assert g_fallback["payload"]["attempted_providers"] == ["naver", "traveltime"]

    assert iso_work["payload"]["destination_label"] == "Work"
    assert iso_work["payload"]["destination_query"] == "Teheran"
    assert iso_work["payload"]["max_travel_minutes"] == 20
    assert iso_work["payload"]["cache_hit"] is False
    assert iso_work["payload"]["geometry_summary"] == {
        "geometry_type": "Polygon",
        "polygon_count": 1,
        "ring_count": 1,
        "vertex_count": 5,
        "bbox": [127.0, 37.49, 127.05, 37.52],
    }
    assert iso_gym["payload"]["destination_label"] == "Gym"
    assert iso_gym["payload"]["max_travel_minutes"] == 15

    assert search_evt["payload"]["outcome"] == "too_few"
    assert search_evt["payload"]["candidate_count"] == 1
    assert search_evt["payload"]["filter_funnel"] == {
        "raw_record_count": 6,
        "excluded_precision_none": 1,
        "geocoded_count": 5,
        "sequential_cascade": {
            "input_count": 5,
            "after_housing_type": 3,
            "after_deal": 2,
            "after_budget": 1,
            "after_floor_space": 1,
            "dropped": {
                "housing_type": 2,
                "deal": 1,
                "budget": 1,
                "floor_space": 0,
            },
        },
        "independent_failures": {
            "housing_type": 2,
            "deal": 2,
            "budget": 1,
            "floor_space": 1,
        },
        "surviving_transaction_count": 1,
        "candidate_count": 1,
    }

    # 2. Warm run: geocode & isochrone cache hits
    sink.clear()
    ctx2 = RunContext(run_id="run-search-1", step_number=2)
    service.search_with_context(criteria, run_context=ctx2)
    recs2 = sink.records(run_id="run-search-1")
    assert [r["event"] for r in recs2] == [
        "geocode",
        "isochrone",
        "geocode",
        "isochrone",
        "search_completed",
    ]
    assert recs2[0]["payload"]["cache_hit"] is True
    assert recs2[0]["payload"]["provider"] == "naver"
    assert recs2[1]["payload"]["cache_hit"] is True
    assert recs2[1]["payload"]["destination_label"] == "Work"
    assert recs2[1]["payload"]["destination_query"] == "Teheran"
    assert recs2[1]["payload"]["geometry_summary"] == iso_work["payload"]["geometry_summary"]
    assert recs2[2]["payload"]["cache_hit"] is True
    assert recs2[2]["payload"]["provider"] == "traveltime"
    assert recs2[3]["payload"]["cache_hit"] is True

    # 3. Disjoint required isochrones short-circuit emits search_completed with empty funnel
    sink.clear()
    disjoint_res = service.search_with_context(
        SearchCriteria(
            commute_constraints=(
                CommuteConstraint(label="W", destination_query="West", max_travel_minutes=10),
                CommuteConstraint(label="E", destination_query="East", max_travel_minutes=10),
            ),
            budget=Budget(),
        ),
        run_context=RunContext(run_id="run-search-1", step_number=3),
    )
    assert disjoint_res.outcome is SearchOutcome.TOO_FEW
    disjoint_evt = sink.records(run_id="run-search-1")[-1]
    assert disjoint_evt["event"] == "search_completed"
    assert isinstance(disjoint_evt["duration_ms"], float) and disjoint_evt["duration_ms"] >= 0.0
    assert disjoint_evt["payload"]["intersection_summary"] is None
    assert disjoint_evt["payload"]["candidate_count"] == 0
    assert disjoint_evt["payload"]["outcome"] == "too_few"

    # 4. Destination not found emits geocode(found=False) before raising DestinationNotFoundError
    sink.clear()
    with pytest.raises(DestinationNotFoundError):
        service.search_with_context(
            SearchCriteria(
                commute_constraints=(
                    CommuteConstraint(label="Work", destination_query="Nowhere", max_travel_minutes=20),
                ),
                budget=Budget(),
            ),
            run_context=RunContext(run_id="run-search-1", step_number=4),
        )
    miss_recs = sink.records(run_id="run-search-1")
    assert [r["event"] for r in miss_recs] == ["geocode"]
    assert isinstance(miss_recs[0]["duration_ms"], float) and miss_recs[0]["duration_ms"] >= 0.0
    assert miss_recs[0]["payload"]["query"] == "Nowhere"
    assert miss_recs[0]["payload"]["found"] is False
    assert miss_recs[0]["payload"]["lat"] is None
    assert miss_recs[0]["payload"]["lon"] is None
    assert miss_recs[0]["payload"]["attempted_providers"] == ["naver", "traveltime"]


def _build_full_turn_housing_db(db_path: Path) -> Path:
    """Create a DB with 12 matching jeonse apartments across 10m/25m/30m plus filtered & none rows."""
    locations: list[dict[str, Any]] = []
    transactions: list[dict[str, Any]] = []
    for i in range(1, 13):
        lon = 127.015 + (i - 1) * 0.004  # 1 inside 10m, 1..4 inside 25m, 1..12 inside 30m
        locations.append(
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
        transactions.append(
            {
                "location_id": i,
                "housing_type": "apartment",
                "deal": "jeonse",
                "amount_manwon": 35_000,
                "monthly_rent_manwon": 0,
                "area_m2": 60.0,
                "floor": 6,
                "building_name": f"강남단지 {i}",
                "build_year": 2019,
                "contract_date": "2026-10-15",
            }
        )

    # Extra records inside the 30m box testing every filter dimension + Precision.NONE
    extras = [
        (101, 127.015, "jibun", "villa", "jeonse", 25_000, 60.0),      # fails HousingType
        (102, 127.015, "jibun", "apartment", "sale", 80_000, 60.0),    # fails Deal
        (103, 127.015, "jibun", "apartment", "jeonse", 75_000, 60.0),  # fails Budget
        (104, 127.015, "jibun", "apartment", "jeonse", 30_000, 22.0),  # fails FloorSpace
        (105, 127.015, "none", "apartment", "jeonse", 30_000, 60.0),   # Precision.NONE dropped
    ]
    for loc_id, lon, prec, ht, deal, amt, area in extras:
        locations.append(
            {
                "id": loc_id,
                "sigungu": "서울특별시 강남구 역삼동",
                "jibun": f"{loc_id}",
                "road": f"역삼로 {loc_id}",
                "lat": 37.50,
                "lon": lon,
                "precision": prec,
            }
        )
        transactions.append(
            {
                "location_id": loc_id,
                "housing_type": ht,
                "deal": deal,
                "amount_manwon": amt,
                "monthly_rent_manwon": 0,
                "area_m2": area,
                "floor": 3,
                "building_name": f"기타 {loc_id}",
                "build_year": 2018,
                "contract_date": "2026-10-10",
            }
        )

    write_db(str(db_path), pd.DataFrame(locations), pd.DataFrame(transactions))
    return db_path


def _rect_lon(min_lon: float, max_lon: float) -> dict[str, Any]:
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


def test_headless_full_search_turns_emit_complete_pipeline_trace_into_in_memory_sink(
    tmp_path: Path,
) -> None:
    db_path = _build_full_turn_housing_db(tmp_path / "full_turn.sqlite")
    cache_path = tmp_path / "full_cache.sqlite"
    sink = InMemoryRunLogSink()

    def naver_http(url: str, _headers: dict[str, str]) -> dict[str, Any]:
        if "Teheran" in url or "%ED%85%8C%ED%97%A4%EB%9E%80" in url:
            return {
                "status": "OK",
                "addresses": [
                    {
                        "roadAddress": "서울특별시 강남구 테헤란로 152",
                        "jibunAddress": "서울특별시 강남구 역삼동 737",
                        "x": "127.02",
                        "y": "37.50",
                    }
                ],
            }
        return {"status": "OK", "addresses": []}

    class _FakeTTGeo:
        def geocoding(self, *, query: str, within_countries: list[str], limit: int) -> dict[str, Any]:
            _ = within_countries, limit
            if query == "Gangnam Gym":
                return {
                    "type": "FeatureCollection",
                    "features": [
                        {
                            "type": "Feature",
                            "geometry": {"type": "Point", "coordinates": [127.02, 37.50]},
                            "properties": {"label": "Gangnam Gym"},
                        }
                    ],
                }
            return {"type": "FeatureCollection", "features": []}

    class _FakeTTIso:
        def time_map_geojson(self, *, arrival_searches: list[Any], **_kw: Any) -> dict[str, Any]:
            seconds = arrival_searches[0].travel_time
            if seconds <= 600:
                geom = _rect_lon(127.014, 127.016)  # 1 matching candidate (+4 filtered, +1 none)
            elif seconds <= 1500:
                geom = _rect_lon(127.014, 127.028)  # 4 matching candidates
            else:
                geom = _rect_lon(127.014, 127.065)  # 12 matching candidates
            return {"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": geom}]}

    llm_outputs = iter(
        [
            # Turn 1 parse -> TOO_MANY (EXTRA_COMMUTE remains unanswered; includes dropped non_positive_bound)
            json.dumps(
                constraint_update_payload(
                    commute_constraints=[
                        {
                            "label": "Work",
                            "destination_query": "Teheran",
                            "max_travel_minutes": 30,
                            "priority": "required",
                            "transport_mode": "public_transport",
                        },
                    ],
                    budget_max_deposit=50_000,
                    budget_max_sale=-1,
                    housing_types=["apartment"],
                    deals=["jeonse"],
                    min_floor_space=50.0,
                )
            ),
            # Turn 1 prompt
            "Do you have any additional commute destinations like a gym or school?",
            # Turn 2 parse -> tighten Work to 10m + add preferred Gym -> TOO_FEW
            json.dumps(
                constraint_update_payload(
                    commute_constraints=[
                        {
                            "label": "Work",
                            "destination_query": "Teheran",
                            "max_travel_minutes": 10,
                            "priority": "required",
                            "transport_mode": "public_transport",
                        },
                        {
                            "label": "Gym",
                            "destination_query": "Gangnam Gym",
                            "max_travel_minutes": 30,
                            "priority": "preferred",
                            "transport_mode": "walking",
                        },
                    ]
                )
            ),
            # Turn 2 sparse prompt
            "Only 1 home matched within 10m; checking options.",
            # Poll relaxation summary prompt
            "Expanding commute to 25m surfaced 3 more homes (4 total).",
            # Turn 3 accept relaxation
            json.dumps(relaxation_feedback_payload(accept_relaxed=True)),
            # Turn 3 final prompt
            "Here are your 4 matching homes!",
            # Turn 4 invalid JSON -> LLMError in submit_reply
            "{broken-json",
            # Turn 5 unknown destination replacing Work -> DestinationNotFoundError
            json.dumps(
                constraint_update_payload(
                    commute_constraints=[
                        {
                            "label": "Work",
                            "destination_query": "UnknownNowhere",
                            "max_travel_minutes": 20,
                            "priority": "required",
                            "transport_mode": "public_transport",
                        }
                    ],
                    replace_commute_targets=["Work"],
                )
            ),
        ]
    )

    class _FakeGemini:
        def __init__(self) -> None:
            self.models = SimpleNamespace(
                generate_content=lambda **_kw: SimpleNamespace(text=next(llm_outputs))
            )

    class _FakeJevClient:
        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def system_one(self, *, state: Any, questions: Any, model: str | None = None) -> Any:
            _ = state, model
            if "next_topic" in questions:
                return SimpleNamespace(
                    choices={
                        "next_topic": SimpleNamespace(
                            choice="extra_commute",
                            confidence=0.84,
                            probabilities={"extra_commute": 0.84},
                        )
                    }
                )
            return SimpleNamespace(
                choices={
                    "relaxation_action": SimpleNamespace(
                        choice="expand_commute",
                        confidence=0.92,
                        probabilities={"expand_commute": 0.92},
                    ),
                    "relaxation_mode": SimpleNamespace(
                        choice="propose",
                        confidence=0.75,
                        probabilities={"propose": 0.75, "auto_apply": 0.25},
                    ),
                }
            )

    geocoder = FallbackGeocoder(
        (
            NaverGeocoder(client_id="id", client_secret="sec", http_get=naver_http),
            TravelTimeGeocoder(client_factory=lambda: _FakeTTGeo()),
        )
    )
    with OptiHomeRuntime(
        cache_path=cache_path,
        housing_db_path=db_path,
        geocoder=geocoder,
        isochrone_provider=TravelTimeIsochroneProvider(client_factory=lambda: _FakeTTIso()),
        llm=GeminiLLMClient(client_factory=lambda: _FakeGemini()),
        classifier=JevClassifier(client_factory=lambda: _FakeJevClient()),
        log_sink=sink,
    ) as runtime:
        s0 = runtime.initial_state(run_id="run-full-trace")

        # Turn 1: TOO_MANY -> full deterministic pipeline event sequence
        s1 = runtime.handle_reply(s0, "Teheran 30m, apartment jeonse 5억, min 50m²")
        assert s1.resolved_outcome is SearchOutcome.TOO_MANY

        step1_recs = [r for r in sink.records(run_id="run-full-trace") if r["step"] == 1]
        assert [r["event"] for r in step1_recs] == [
            "run_started",
            "turn_started",
            "llm_call",
            "geocode",
            "isochrone",
            "search_completed",
            "classifier_call",
            "llm_call",
            "turn_completed",
        ]

        parse_rec = step1_recs[2]
        assert parse_rec["payload"]["dropped_fields"] == [
            {"field": "budget_max_sale", "raw_value": -1, "reason": "non_positive_bound"}
        ]
        geo1, iso1 = step1_recs[3], step1_recs[4]
        assert isinstance(geo1["duration_ms"], float) and geo1["duration_ms"] >= 0.0
        assert isinstance(iso1["duration_ms"], float) and iso1["duration_ms"] >= 0.0
        assert geo1["payload"]["provider"] == "naver"
        assert geo1["payload"]["provider_role"] == "primary"
        assert geo1["payload"]["cache_hit"] is False
        assert iso1["payload"]["destination_label"] == "Work"
        assert iso1["payload"]["geometry_summary"]["polygon_count"] == 1

        search1 = step1_recs[5]
        assert isinstance(search1["duration_ms"], float) and search1["duration_ms"] >= 0.0
        assert search1["payload"]["outcome"] == "too_many"
        assert search1["payload"]["candidate_count"] == 12
        assert search1["payload"]["filter_funnel"] == {
            "raw_record_count": 17,
            "excluded_precision_none": 1,
            "geocoded_count": 16,
            "sequential_cascade": {
                "input_count": 16,
                "after_housing_type": 15,
                "after_deal": 14,
                "after_budget": 13,
                "after_floor_space": 12,
                "dropped": {
                    "housing_type": 1,
                    "deal": 1,
                    "budget": 1,
                    "floor_space": 1,
                },
            },
            "independent_failures": {
                "housing_type": 1,
                "deal": 1,
                "budget": 1,
                "floor_space": 1,
            },
            "surviving_transaction_count": 12,
            "candidate_count": 12,
        }

        cls1 = step1_recs[6]
        assert isinstance(cls1["duration_ms"], float) and cls1["duration_ms"] >= 0.0
        assert cls1["payload"]["operation"] == "choose_next_topic"
        assert cls1["payload"]["choices"]["next_topic"]["choice"] == "extra_commute"
        assert cls1["payload"]["choices"]["next_topic"]["probabilities"] == {"extra_commute": 0.84}
        assert cls1["payload"]["choices"]["next_topic"]["confidence"] == 0.84

        # Turn 2: TOO_FEW + cache hit on Teheran + fallback traveltime on Gym + background relaxation
        s2 = runtime.handle_reply(s1, "Actually 10m to Teheran, and Gym 30m walk")
        assert s2.resolved_outcome is SearchOutcome.TOO_FEW
        s2 = _poll_until_settled(runtime, s2)
        assert s2.relaxation_status is RelaxationStatus.READY

        step2_recs = [r for r in sink.records(run_id="run-full-trace") if r["step"] == 2]
        step2_geos = [r for r in step2_recs if r["event"] == "geocode"]
        assert any(
            g["payload"]["query"] == "Teheran"
            and g["payload"]["provider"] == "naver"
            and g["payload"]["cache_hit"] is True
            for g in step2_geos
        )
        assert any(
            g["payload"]["query"] == "Gangnam Gym"
            and g["payload"]["provider"] == "traveltime"
            and g["payload"]["provider_role"] == "fallback"
            for g in step2_geos
        )
        step2_searches = [r for r in step2_recs if r["event"] == "search_completed"]
        assert [s["payload"]["outcome"] for s in step2_searches] == ["too_few", "target_reached"]
        assert step2_searches[1]["payload"]["candidate_count"] == 4
        step2_cls = [r for r in step2_recs if r["event"] == "classifier_call"]
        assert len(step2_cls) == 1
        assert isinstance(step2_cls[0]["duration_ms"], float) and step2_cls[0]["duration_ms"] >= 0.0
        assert step2_cls[0]["payload"]["operation"] == "choose_relaxation"
        assert step2_cls[0]["payload"]["choices"]["relaxation_action"]["choice"] == "expand_commute"
        assert step2_cls[0]["payload"]["choices"]["relaxation_mode"] == {
            "question": "relaxation_mode",
            "choice": "propose",
            "confidence": 0.75,
            "probabilities": {"auto_apply": 0.25, "propose": 0.75},
        }

        # Turn 3: Accept relaxation -> TARGET_REACHED (reuses relaxed search result)
        s3 = runtime.handle_reply(s2, "Yes, 25m works")
        assert s3.resolved_outcome is SearchOutcome.TARGET_REACHED
        step3_recs = [r for r in sink.records(run_id="run-full-trace") if r["step"] == 3]
        assert [r["event"] for r in step3_recs] == [
            "turn_started",
            "llm_call",
            "llm_call",
            "turn_completed",
        ]
        assert step3_recs[1]["payload"]["operation"] == "relaxation parsing"
        assert step3_recs[1]["payload"]["parsed_output"]["accept_relaxed"] is True
        assert step3_recs[2]["payload"]["operation"] == "prompt generation"
        assert step3_recs[2]["payload"]["parsed_output"] == "Here are your 4 matching homes!"

        # Turn 4: submit_reply invalid JSON -> failed llm_call + error + turn_completed(status="error")
        before_t4 = len(sink.records(run_id="run-full-trace"))
        s4_err = runtime.submit_reply(s3, "bad json turn")
        assert s4_err.error_diagnostics is not None
        step4_recs = sink.records(run_id="run-full-trace")[before_t4:]
        assert [r["event"] for r in step4_recs] == [
            "turn_started",
            "llm_call",
            "error",
            "turn_completed",
        ]
        assert step4_recs[1]["payload"]["raw_text"] == "{broken-json"
        assert step4_recs[1]["payload"]["error"]["error_type"] == "LLMError"

        # Turn 5: unknown destination -> geocode(found=False) + error + turn_completed(status="error")
        before_t5 = len(sink.records(run_id="run-full-trace"))
        s5_err = runtime.handle_reply(s3, "UnknownNowhere 20m")
        assert s5_err.error_diagnostics is not None
        step5_recs = sink.records(run_id="run-full-trace")[before_t5:]
        assert [r["event"] for r in step5_recs] == [
            "turn_started",
            "llm_call",
            "geocode",
            "error",
            "turn_completed",
        ]
        assert step5_recs[2]["payload"]["query"] == "UnknownNowhere"
        assert step5_recs[2]["payload"]["found"] is False
        assert s5_err.criteria.commute_constraints == s3.criteria.commute_constraints

    # Every emitted line has uniform envelope, valid timestamp, and zero raw coordinates
    for line, rec in zip(
        sink.lines(run_id="run-full-trace"),
        sink.records(run_id="run-full-trace"),
        strict=True,
    ):
        assert set(rec.keys()) == {"ts", "run_id", "step", "event", "duration_ms", "payload"}
        assert datetime.fromisoformat(rec["ts"]).tzinfo is not None
        assert "coordinates" not in line


def _run_cancelled_relaxation_scenario(
    tmp_path: Path,
    *,
    run_id: str,
    db_name: str,
    gate: threading.Event,
    started: threading.Event,
    block_in_classifier: bool,
) -> tuple[tuple[dict[str, Any], ...], tuple[dict[str, Any], ...]]:
    sink = InMemoryRunLogSink()

    class _CancelTestClassifier:
        def choose_next_topic(self, **_kw: Any) -> QuestionTopic:
            return QuestionTopic.BUDGET

        def choose_relaxation(
            self,
            *,
            available_actions: Sequence[RelaxationAction],
            **_kw: Any,
        ) -> RelaxationDecision:
            if block_in_classifier:
                started.set()
                gate.wait(timeout=5.0)
            return RelaxationDecision(action=available_actions[0], mode=RelaxationMode.PROPOSE)

    class _CancelTestLLM:
        def parse_constraints(self, *_args: Any, **_kw: Any) -> ConstraintUpdate:
            return ConstraintUpdate(
                commute_constraints=(
                    CommuteConstraint(
                        label="Work",
                        destination_query="강남역",
                        max_travel_minutes=15,
                    ),
                )
            )

        def parse_relaxation_reply(self, *_args: Any, **_kw: Any) -> RelaxationFeedback:
            return RelaxationFeedback()

        def generate_prompt(self, **_kw: Any) -> str:
            return "Sparse"

    class _CancelTestGeo:
        def geocode(self, query: str) -> GeocodedLocation | None:
            return GeocodedLocation(query=query, lat=37.5, lon=127.03)

    class _CancelTestIso:
        def get_isochrone(self, *, max_travel_minutes: int, **_kw: Any) -> dict[str, Any]:
            if not block_in_classifier and max_travel_minutes > 15:
                started.set()
                gate.wait(timeout=5.0)
            return _rect_lon(127.01, 127.06)

    class _CancelTestRepo:
        def query_transactions_in_area(self, *_a: Any, **_kw: Any) -> list[Any]:
            return []

    with OptiHomeRuntime(
        cache_path=tmp_path / db_name,
        geocoder=_CancelTestGeo(),
        isochrone_provider=_CancelTestIso(),
        housing_repo=_CancelTestRepo(),
        llm=_CancelTestLLM(),
        classifier=_CancelTestClassifier(),
        log_sink=sink,
    ) as runtime:
        s0 = runtime.initial_state(run_id=run_id)
        s1 = runtime.handle_reply(s0, "강남역 15분")
        assert s1.resolved_outcome is SearchOutcome.TOO_FEW
        assert started.wait(timeout=3.0)

        s_reset = runtime.reset_session(s1)
        gate.set()
        runtime.relaxation_runner.shutdown(wait=True)
        return sink.records(run_id=run_id), sink.records(run_id=s_reset.run_id)


def test_cancelled_background_relaxation_does_not_leak_classifier_trace_after_reset(
    tmp_path: Path,
) -> None:
    old_records, new_records = _run_cancelled_relaxation_scenario(
        tmp_path,
        run_id="run-cancel-1",
        db_name="cancel_trace.sqlite",
        gate=threading.Event(),
        started=threading.Event(),
        block_in_classifier=True,
    )
    assert old_records[-1]["event"] == "run_reset"
    assert not any(r["event"] == "classifier_call" for r in old_records)
    assert [r["event"] for r in new_records] == ["run_started"]


def test_cancelled_background_relaxation_does_not_leak_relaxed_search_trace_after_reset(
    tmp_path: Path,
) -> None:
    old_records, new_records = _run_cancelled_relaxation_scenario(
        tmp_path,
        run_id="run-cancel-search",
        db_name="cancel_search_trace.sqlite",
        gate=threading.Event(),
        started=threading.Event(),
        block_in_classifier=False,
    )
    assert old_records[-1]["event"] == "run_reset"
    assert sum(1 for r in old_records if r["event"] == "search_completed") == 1
    assert [r["event"] for r in new_records] == ["run_started"]
