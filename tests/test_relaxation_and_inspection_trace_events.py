"""Tests for background relaxation, candidate inspection, concurrency, and full-run traces."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Self

import pandas as pd
import pytest
from _llm_wire_helpers import constraint_update_payload, relaxation_feedback_payload
from housing import write_db

from optihome.adapters import (
    CachedNeighborhoodAssessor,
    FallbackGeocoder,
    GeminiLLMClient,
    GeminiNeighborhoodAssessor,
    JevClassifier,
    NaverGeocoder,
    SqliteApiCache,
    TravelTimeGeocoder,
    TravelTimeIsochroneProvider,
)
from optihome.app._diagnostics import (
    call_assessor,
    emit_trace_event,
    trace_cancellation_guard,
)
from optihome.app.relaxation import BackgroundRelaxationRunner
from optihome.app.run_logger import InMemoryRunLogSink, RunLogger
from optihome.app.runtime import OptiHomeRuntime
from optihome.domain import (
    AssessmentDiagnostics,
    Budget,
    Candidate,
    CandidateSelectionSource,
    CommuteConstraint,
    ConstraintUpdate,
    Deal,
    GeocodedLocation,
    HousingType,
    NeighborhoodAssessmentStatus,
    Precision,
    Priority,
    QuestionTopic,
    RelaxationAction,
    RelaxationDecision,
    RelaxationFeedback,
    RelaxationMode,
    RelaxationStatus,
    RunContext,
    SearchCriteria,
    SearchOutcome,
    SearchResult,
    candidate_key,
    serialize_domain,
)
from optihome.ports import ClassificationError


def _sample_candidate(
    location_id: int = 1,
    *,
    housing_type: HousingType = HousingType.APARTMENT,
    deal: Deal = Deal.JEONSE,
    precision: Precision = Precision.JIBUN,
    lat: float = 37.50,
    lon: float = 127.02,
    building_name: str | None = None,
) -> Candidate:
    return Candidate(
        location_id=location_id,
        housing_type=housing_type,
        deal=deal,
        precision=precision,
        transaction_count=2,
        lat=lat,
        lon=lon,
        address=f"서울특별시 강남구 역삼동 {100 + location_id}",
        building_name=building_name or f"테스트단지 {location_id}",
        latest_amount_manwon=35_000,
        latest_monthly_rent_manwon=0,
        latest_floor_space=59.5,
        latest_contract_date="2026-10-15",
    )


def test_slice1_serialization_trace_guard_and_closed_run_sink(tmp_path: Path) -> None:
    cand = _sample_candidate(location_id=7)
    key = candidate_key(cand)
    decision = RelaxationDecision(
        action=RelaxationAction.EXPAND_COMMUTE,
        mode=RelaxationMode.PROPOSE,
    )
    assert serialize_domain(decision) == {
        "action": "expand_commute",
        "mode": "propose",
    }

    diag = AssessmentDiagnostics(
        cache_hit=False,
        outcome=NeighborhoodAssessmentStatus.READY,
        model="gemini-test",
        candidate_key=key,
    )
    assert serialize_domain(diag)["candidate_key"] == [7, "apartment", "jeonse"]

    class _SimpleAssessor:
        model = "simple-assessor-v1"

        def assess(self, *_a: Any, **_kw: Any) -> Any:
            return None

    cached = CachedNeighborhoodAssessor(
        inner=_SimpleAssessor(),
        cache=SqliteApiCache(tmp_path / "slice1_cache.sqlite"),
    )
    assert cached.model == "simple-assessor-v1"

    assessor_res = call_assessor(
        cached,
        cand,
        criteria=SearchCriteria(commute_constraints=(), budget=Budget()),
        run_context=RunContext(run_id="run-slice1", step_number=2),
    )
    assert assessor_res.diagnostics.candidate_key == key

    mem_sink = InMemoryRunLogSink()
    logger = RunLogger(sink=mem_sink)
    ctx = RunContext(run_id="run-slice1", step_number=2)
    cancel_evt = threading.Event()
    with trace_cancellation_guard(cancel_evt):
        emit_trace_event(logger, ctx, event="relaxation_started", payload={"decision": decision})
        cancel_evt.set()
        emit_trace_event(logger, ctx, event="relaxation_completed", payload={"status": "cancelled"})
    assert (
        logger.log(
            run_id="run-slice1",
            step=2,
            event="relaxation_completed",
            payload={"late": True},
            cancel_event=cancel_evt,
        )
        is None
    )
    assert [r["event"] for r in mem_sink.records(run_id="run-slice1")] == ["relaxation_started"]

    file_logger = RunLogger(log_dir=tmp_path / "closed_run_logs")
    file_logger.log(run_id="run-closed", step=1, event="run_started", payload={})
    run_file = file_logger.file_for_run("run-closed")
    assert run_file is not None
    file_logger.close_run("run-closed")
    file_logger.log(run_id="run-closed", step=1, event="relaxation_completed", payload={"late": True})
    file_logger.close()
    assert len(run_file.read_text(encoding="utf-8").splitlines()) == 1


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


def _make_search_result(criteria: SearchCriteria, count: int) -> SearchResult:
    cands = [_sample_candidate(location_id=i) for i in range(1, count + 1)]
    outcome = SearchOutcome.TOO_FEW if count < 3 else (
        SearchOutcome.TARGET_REACHED if count <= 10 else SearchOutcome.TOO_MANY
    )
    return SearchResult(
        resolved_constraints=(),
        required_intersection_geojson=_rect_poly(127.01, 127.05),
        candidates=cands,
        outcome=outcome,
        total_matching_transactions=count * 2,
    )


def _poll_runner(runner: BackgroundRelaxationRunner, job_id: int) -> Any:
    deadline = time.monotonic() + 3.0
    res = runner.poll(job_id)
    while res is None and time.monotonic() < deadline:
        time.sleep(0.01)
        res = runner.poll(job_id)
    assert res is not None
    return res


def test_background_relaxation_emits_started_and_completed_with_originating_context() -> None:
    sink = InMemoryRunLogSink()
    logger = RunLogger(sink=sink)
    started_gate = threading.Event()
    release_gate = threading.Event()
    observed_threads: list[str] = []

    class _MultiStepSearch:
        def search(self, criteria: SearchCriteria) -> SearchResult:
            return self.search_with_context(criteria, run_context=None)

        def search_with_context(
            self,
            criteria: SearchCriteria,
            *,
            run_context: RunContext | None = None,
        ) -> SearchResult:
            _ = run_context
            # Step 1 (after expand_commute): 2 candidates (< MIN_CANDIDATES=3)
            # Step 2 (after increase_budget): 5 candidates (TARGET_REACHED)
            if criteria.budget.max_deposit is not None and criteria.budget.max_deposit > 30_000:
                return _make_search_result(criteria, 5)
            return _make_search_result(criteria, 2)

    class _MultiStepClassifier:
        def __init__(self) -> None:
            self._decisions = iter(
                [
                    RelaxationDecision(
                        action=RelaxationAction.EXPAND_COMMUTE,
                        mode=RelaxationMode.AUTO_APPLY,
                    ),
                    RelaxationDecision(
                        action=RelaxationAction.INCREASE_BUDGET,
                        mode=RelaxationMode.PROPOSE,
                    ),
                ]
            )

        def choose_next_topic(self, **_kw: Any) -> QuestionTopic:
            return QuestionTopic.BUDGET

        def choose_relaxation(self, **_kw: Any) -> RelaxationDecision:
            observed_threads.append(threading.current_thread().name)
            started_gate.set()
            assert release_gate.wait(timeout=5.0)
            return next(self._decisions)

    criteria = SearchCriteria(
        commute_constraints=(
            CommuteConstraint(
                label="Work",
                destination_query="강남역",
                max_travel_minutes=15,
                priority=Priority.REQUIRED,
            ),
        ),
        budget=Budget(max_deposit=30_000),
    )
    initial_result = _make_search_result(criteria, 1)
    runner = BackgroundRelaxationRunner(
        search_service=_MultiStepSearch(),
        classifier=_MultiStepClassifier(),
        max_workers=1,
        max_steps=2,
        run_logger=logger,
    )
    try:
        ctx = RunContext(run_id="run-relax-ok", step_number=3)
        job_id = runner.start(
            criteria=criteria,
            original_result=initial_result,
            locked_actions=frozenset({RelaxationAction.BROADEN_DEALS}),
            last_user_text="강남역 15분 전세 3억 이하",
            run_context=ctx,
        )
        assert job_id is not None
        assert started_gate.wait(timeout=3.0)

        in_flight = sink.records(run_id="run-relax-ok")
        assert [r["event"] for r in in_flight] == ["relaxation_started"]
        started_evt = in_flight[0]
        assert started_evt["step"] == 3
        assert started_evt["duration_ms"] is None
        assert started_evt["payload"]["job_id"] == job_id
        assert started_evt["payload"]["worker_thread"].startswith("optihome-relax")
        assert started_evt["payload"]["original_candidate_count"] == 1
        assert started_evt["payload"]["locked_actions"] == ["broaden_deals"]
        assert started_evt["payload"]["available_actions"] == [
            "expand_commute",
            "increase_budget",
        ]
        assert started_evt["payload"]["max_steps"] == 2
        assert started_evt["payload"]["criteria"] == serialize_domain(criteria)

        release_gate.set()
        job_res = _poll_runner(runner, job_id)
        assert job_res.attempt is not None
        assert job_res.attempt.additional_candidates == 4

        all_recs = sink.records(run_id="run-relax-ok")
        completed_evts = [r for r in all_recs if r["event"] == "relaxation_completed"]
        assert len(completed_evts) == 1
        done_evt = completed_evts[0]
        assert done_evt["step"] == 3
        assert isinstance(done_evt["duration_ms"], float) and done_evt["duration_ms"] >= 0.0
        assert done_evt["payload"]["job_id"] == job_id
        assert done_evt["payload"]["worker_thread"] == observed_threads[0]
        assert done_evt["payload"]["status"] == "ok"
        assert done_evt["payload"]["actions_applied"] == ["expand_commute", "increase_budget"]
        assert done_evt["payload"]["decisions"] == [
            {"action": "expand_commute", "mode": "auto_apply"},
            {"action": "increase_budget", "mode": "propose"},
        ]
        assert done_evt["payload"]["mode"] == "propose"
        assert done_evt["payload"]["original_candidate_count"] == 1
        assert done_evt["payload"]["candidate_count"] == 5
        assert done_evt["payload"]["additional_candidates"] == 4
        assert done_evt["payload"]["outcome"] == "target_reached"
        assert done_evt["payload"]["error"] is None
    finally:
        release_gate.set()
        runner.shutdown(wait=True)


def test_background_relaxation_emits_completed_with_error_and_traceback_on_worker_failure() -> None:
    sink = InMemoryRunLogSink()
    logger = RunLogger(sink=sink)
    criteria = SearchCriteria(
        commute_constraints=(
            CommuteConstraint(label="Work", destination_query="강남역", max_travel_minutes=15),
        ),
        budget=Budget(max_deposit=30_000),
    )
    initial_result = _make_search_result(criteria, 1)

    # Case 1: ClassificationError inside worker
    class _FailingClassifier:
        def choose_next_topic(self, **_kw: Any) -> QuestionTopic:
            return QuestionTopic.BUDGET

        def choose_relaxation(self, **_kw: Any) -> RelaxationDecision:
            raise ClassificationError("Jev unavailable")

    runner1 = BackgroundRelaxationRunner(
        search_service=SimpleNamespace(search=lambda _c: initial_result),
        classifier=_FailingClassifier(),
        max_workers=1,
        run_logger=logger,
    )
    try:
        job1 = runner1.start(
            criteria=criteria,
            original_result=initial_result,
            run_context=RunContext(run_id="run-relax-err-1", step_number=2),
        )
        assert job1 is not None
        res1 = _poll_runner(runner1, job1)
        assert res1.error_diagnostics is not None
    finally:
        runner1.shutdown(wait=True)

    recs1 = sink.records(run_id="run-relax-err-1")
    assert [r["event"] for r in recs1] == ["relaxation_started", "classifier_call", "relaxation_completed"]
    comp1 = recs1[2]
    assert comp1["step"] == 2
    assert isinstance(comp1["duration_ms"], float) and comp1["duration_ms"] >= 0.0
    assert comp1["payload"]["status"] == "error"
    assert comp1["payload"]["candidate_count"] is None
    assert comp1["payload"]["decisions"] == []
    assert comp1["payload"]["error"]["error_type"] == "ClassificationError"
    assert comp1["payload"]["error"]["message"] == "Jev unavailable"
    assert "Traceback (most recent call last):" in comp1["payload"]["error"]["traceback"]

    # Case 2: Search crash after Jev chose RelaxationAction & RelaxationMode
    class _OkClassifier:
        def choose_next_topic(self, **_kw: Any) -> QuestionTopic:
            return QuestionTopic.BUDGET

        def choose_relaxation(self, **_kw: Any) -> RelaxationDecision:
            return RelaxationDecision(
                action=RelaxationAction.EXPAND_COMMUTE,
                mode=RelaxationMode.AUTO_APPLY,
            )

    class _CrashingSearch:
        def search(self, _c: SearchCriteria) -> SearchResult:
            raise RuntimeError("Housing SQLite locked")

    runner2 = BackgroundRelaxationRunner(
        search_service=_CrashingSearch(),
        classifier=_OkClassifier(),
        max_workers=1,
        run_logger=logger,
    )
    try:
        job2 = runner2.start(
            criteria=criteria,
            original_result=initial_result,
            run_context=RunContext(run_id="run-relax-err-2", step_number=4),
        )
        assert job2 is not None
        res2 = _poll_runner(runner2, job2)
        assert res2.error_diagnostics is not None
    finally:
        runner2.shutdown(wait=True)

    recs2 = sink.records(run_id="run-relax-err-2")
    assert [r["event"] for r in recs2] == ["relaxation_started", "classifier_call", "relaxation_completed"]
    comp2 = recs2[2]
    assert comp2["step"] == 4
    assert comp2["payload"]["status"] == "error"
    assert comp2["payload"]["decisions"] == [
        {"action": "expand_commute", "mode": "auto_apply"}
    ]
    assert comp2["payload"]["mode"] == "auto_apply"
    assert comp2["payload"]["candidate_count"] is None
    assert comp2["payload"]["error"]["error_type"] == "RuntimeError"
    assert comp2["payload"]["error"]["message"] == "Housing SQLite locked"
    assert "RuntimeError: Housing SQLite locked" in comp2["payload"]["error"]["traceback"]


def test_cancelled_background_relaxation_suppresses_late_completed_in_jsonl_file_sink(
    tmp_path: Path,
) -> None:
    log_dir = tmp_path / "cancel_file_logs"
    started = threading.Event()
    gate = threading.Event()

    class _GatedClassifier:
        def choose_next_topic(self, **_kw: Any) -> QuestionTopic:
            return QuestionTopic.BUDGET

        def choose_relaxation(self, **_kw: Any) -> RelaxationDecision:
            started.set()
            gate.wait(timeout=5.0)
            return RelaxationDecision(
                action=RelaxationAction.EXPAND_COMMUTE,
                mode=RelaxationMode.PROPOSE,
            )

    class _OneTxRepo:
        def query_transactions_in_area(self, *_a: Any, **_kw: Any) -> list[Any]:
            return []

    class _StubGeo:
        def geocode(self, q: str) -> GeocodedLocation | None:
            return GeocodedLocation(query=q, lat=37.5, lon=127.03)

    class _StubIso:
        def get_isochrone(self, **_kw: Any) -> dict[str, Any]:
            return _rect_poly(127.01, 127.06)

    class _StubLLM:
        def parse_constraints(self, *_a: Any, **_kw: Any) -> ConstraintUpdate:
            return ConstraintUpdate(
                commute_constraints=(
                    CommuteConstraint(label="Work", destination_query="강남역", max_travel_minutes=15),
                )
            )

        def parse_relaxation_reply(self, *_a: Any, **_kw: Any) -> RelaxationFeedback:
            return RelaxationFeedback()

        def generate_prompt(self, **_kw: Any) -> str:
            return "Sparse"

    with OptiHomeRuntime(
        cache_path=tmp_path / "cancel_file_cache.sqlite",
        geocoder=_StubGeo(),
        isochrone_provider=_StubIso(),
        housing_repo=_OneTxRepo(),
        llm=_StubLLM(),
        classifier=_GatedClassifier(),
        log_dir=log_dir,
    ) as runtime:
        s0 = runtime.initial_state(run_id="run-cancel-file")
        s1 = runtime.handle_reply(s0, "강남역 15분")
        assert s1.resolved_outcome is SearchOutcome.TOO_FEW
        assert started.wait(timeout=3.0)

        old_file = runtime.run_logger.file_for_run("run-cancel-file")
        assert old_file is not None

        s_reset = runtime.reset_session(s1)
        gate.set()
        runtime.relaxation_runner.shutdown(wait=True)

        old_lines = old_file.read_text(encoding="utf-8").splitlines()
        old_records = [json.loads(line) for line in old_lines]
        assert old_records[-1]["event"] == "run_reset"
        assert "relaxation_started" in [r["event"] for r in old_records]
        assert not any(r["event"] == "relaxation_completed" for r in old_records)
        assert s_reset.run_id != "run-cancel-file"


def test_candidate_selected_trace_events_cover_sources_noop_close_and_reselection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from streamlit.testing.v1 import AppTest

    from optihome.ui.map import candidate_marker_tooltip

    sink = InMemoryRunLogSink()
    geo = GeocodedLocation(query="강남역", lat=37.5, lon=127.03, road_address="강남역")
    work = CommuteConstraint(label="Work", destination_query="강남역", max_travel_minutes=30)
    txs = [
        SimpleNamespace(
            housing_type=HousingType.APARTMENT,
            deal=Deal.JEONSE,
            amount_manwon=35_000,
            monthly_rent_manwon=0,
            floor_space=59.5,
            location_id=i,
            precision=Precision.JIBUN,
            lat=37.50,
            lon=127.02 + i * 0.001,
            sigungu="서울특별시 강남구 역삼동",
            jibun=str(i),
            road=f"테헤란로 {i}",
            building_name=f"테스트단지 {i}",
            contract_date="2026-10-15",
        )
        for i in range(1, 5)
    ]

    class _Repo:
        def query_transactions_in_area(self, *_a: Any, **_kw: Any) -> list[Any]:
            from optihome.domain import Transaction

            return [
                Transaction(
                    housing_type=t.housing_type,
                    deal=t.deal,
                    amount_manwon=t.amount_manwon,
                    monthly_rent_manwon=t.monthly_rent_manwon,
                    floor_space=t.floor_space,
                    location_id=t.location_id,
                    precision=t.precision,
                    lat=t.lat,
                    lon=t.lon,
                    sigungu=t.sigungu,
                    jibun=t.jibun,
                    road=t.road,
                    building_name=t.building_name,
                    contract_date=t.contract_date,
                )
                for t in txs
            ]

    class _LLM:
        def parse_constraints(self, *_a: Any, **_kw: Any) -> ConstraintUpdate:
            return ConstraintUpdate(
                commute_constraints=(work,),
                budget_max_deposit=50_000,
                deals=(Deal.JEONSE,),
                housing_types=(HousingType.APARTMENT,),
                min_floor_space=50.0,
            )

        def parse_relaxation_reply(self, *_a: Any, **_kw: Any) -> RelaxationFeedback:
            return RelaxationFeedback()

        def generate_prompt(self, **_kw: Any) -> str:
            return "Results ready"

    class _Cls:
        def choose_next_topic(self, **_kw: Any) -> QuestionTopic:
            return QuestionTopic.BUDGET

        def choose_relaxation(self, **_kw: Any) -> RelaxationDecision:
            return RelaxationDecision(
                action=RelaxationAction.EXPAND_COMMUTE,
                mode=RelaxationMode.PROPOSE,
            )

    click_payload: dict[str, Any] = {}
    monkeypatch.setattr("optihome.ui.map.st_folium", lambda *_a, **_kw: dict(click_payload))
    app_path = Path(__file__).resolve().parents[1] / "src" / "optihome" / "app" / "main.py"

    with OptiHomeRuntime(
        cache_path=tmp_path / "cand_sel_cache.sqlite",
        geocoder=SimpleNamespace(geocode=lambda q: geo if q == "강남역" else None),
        isochrone_provider=SimpleNamespace(get_isochrone=lambda **_kw: _rect_poly(127.01, 127.06)),
        housing_repo=_Repo(),
        llm=_LLM(),
        classifier=_Cls(),
        neighborhood_assessor=SimpleNamespace(assess=lambda *_a, **_kw: None),
        log_sink=sink,
    ) as runtime:
        at = AppTest.from_file(str(app_path))
        at.session_state["runtime"] = runtime
        at.run(timeout=15)
        run_id = at.session_state["wizard_state"].run_id

        at.text_area[0].input("강남역 30분 전세 아파트 5억 50m²")
        at.button[0].click().run(timeout=15)
        state = at.session_state["wizard_state"]
        assert state.resolved_outcome is SearchOutcome.TARGET_REACHED
        c1, c2 = state.last_result.candidates[0], state.last_result.candidates[1]

        # 1. Ranked list Inspect click emits candidate_selected with source="ranked_list"
        btn_key1 = f"inspect_ranked_{c1.location_id}_{c1.housing_type.value}_{c1.deal.value}"
        next(b for b in at.button if b.key == btn_key1).click().run(timeout=15)
        assert not at.exception

        # 2. Map pin click on c2 emits candidate_selected with source="map_pin" and previous key
        click_payload["last_object_clicked_tooltip"] = candidate_marker_tooltip(c2)
        click_payload["last_object_clicked"] = {"lat": c2.lat, "lng": c2.lon}
        click_payload["last_object_clicked_count"] = 1
        at.run(timeout=15)
        assert not at.exception

        # 3. Passive rerun with same map payload emits no duplicate candidate_selected
        at.run(timeout=15)
        assert not at.exception

        # 4. Close inspection emits no candidate_selected; re-selecting c2 via runtime emits again
        next(b for b in at.button if b.label == "닫기").click().run(timeout=15)
        assert not at.exception
        closed_state = at.session_state["wizard_state"]
        assert runtime.select_candidate(closed_state, None) is closed_state
        reselected = runtime.select_candidate(closed_state, candidate_key(c2))
        assert runtime.select_candidate(reselected, candidate_key(c2)) is reselected

    sel_events = [r for r in sink.records(run_id=run_id) if r["event"] == "candidate_selected"]
    assert len(sel_events) == 3

    e1, e2, e3 = sel_events
    assert e1["step"] == 2
    assert e1["duration_ms"] is None
    assert e1["payload"]["candidate"] == serialize_domain(c1)
    assert e1["payload"]["candidate_key"] == [c1.location_id, "apartment", "jeonse"]
    assert e1["payload"]["rank"] == 1
    assert e1["payload"]["previous_candidate_key"] is None
    assert e1["payload"]["selection_source"] == "ranked_list"

    assert e2["payload"]["candidate"] == serialize_domain(c2)
    assert e2["payload"]["rank"] == 2
    assert e2["payload"]["previous_candidate_key"] == [c1.location_id, "apartment", "jeonse"]
    assert e2["payload"]["selection_source"] == "map_pin"

    assert e3["payload"]["candidate"] == serialize_domain(c2)
    assert e3["payload"]["rank"] == 2
    assert e3["payload"]["previous_candidate_key"] is None
    assert e3["payload"]["selection_source"] is None


def test_neighborhood_assessment_trace_events_cover_cache_unavailable_and_errors(
    tmp_path: Path,
) -> None:
    sink = InMemoryRunLogSink()
    geo = GeocodedLocation(query="강남역", lat=37.5, lon=127.03, road_address="강남역")
    work = CommuteConstraint(label="Work", destination_query="강남역", max_travel_minutes=30)

    c1 = _sample_candidate(location_id=1)
    c2 = _sample_candidate(location_id=2)
    c3 = _sample_candidate(location_id=3)
    responses = iter(
        [
            SimpleNamespace(
                text=json.dumps(
                    {
                        "summary": "Great walkable block.",
                        "highlights": ["Subway nearby", "  "],
                        "concerns": ["Street noise"],
                    }
                )
            ),
            SimpleNamespace(text="{invalid-json-assessment"),
        ]
    )

    class _ModeAssessor:
        def __init__(self) -> None:
            self.mode = "gemini"
            self._gemini = GeminiNeighborhoodAssessor(
                client_factory=lambda: SimpleNamespace(
                    models=SimpleNamespace(generate_content=lambda **_kw: next(responses))
                )
            )

        @property
        def model(self) -> str:
            return self._gemini.model

        def assess_with_diagnostics(self, cand: Candidate, *, criteria: SearchCriteria) -> Any:
            if self.mode == "unavailable":
                return SimpleNamespace(
                    assessment=None,
                    diagnostics=AssessmentDiagnostics(
                        cache_hit=False,
                        outcome=NeighborhoodAssessmentStatus.UNAVAILABLE,
                        model="stub-unavailable",
                        duration_ms=4.2,
                    ),
                )
            if self.mode == "unhandled":
                raise RuntimeError("Unexpected assessor crash")
            return self._gemini.assess_with_diagnostics(cand, criteria=criteria)

        def assess(self, cand: Candidate, *, criteria: SearchCriteria) -> Any:
            return self.assess_with_diagnostics(cand, criteria=criteria).assessment

    from optihome.domain import Transaction

    tx_list = [
        Transaction(
            housing_type=c.housing_type,
            deal=c.deal,
            amount_manwon=c.latest_amount_manwon,
            monthly_rent_manwon=0,
            floor_space=c.latest_floor_space,
            location_id=c.location_id,
            precision=c.precision,
            lat=c.lat,
            lon=c.lon,
            sigungu="서울특별시 강남구 역삼동",
            jibun=str(c.location_id),
            road=f"테헤란로 {c.location_id}",
            building_name=c.building_name,
            contract_date=c.latest_contract_date,
        )
        for c in (c1, c2, c3)
    ]

    assessor = _ModeAssessor()
    with OptiHomeRuntime(
        cache_path=tmp_path / "assess_trace_cache.sqlite",
        geocoder=SimpleNamespace(geocode=lambda q: geo if q == "강남역" else None),
        isochrone_provider=SimpleNamespace(get_isochrone=lambda **_kw: _rect_poly(127.01, 127.06)),
        housing_repo=SimpleNamespace(query_transactions_in_area=lambda *_a, **_kw: tx_list),
        llm=SimpleNamespace(
            parse_constraints=lambda *_a, **_kw: ConstraintUpdate(commute_constraints=(work,)),
            parse_relaxation_reply=lambda *_a, **_kw: RelaxationFeedback(),
            generate_prompt=lambda **_kw: "Ready",
        ),
        classifier=SimpleNamespace(
            choose_next_topic=lambda **_kw: QuestionTopic.BUDGET,
            choose_relaxation=lambda **_kw: RelaxationDecision(
                action=RelaxationAction.EXPAND_COMMUTE,
                mode=RelaxationMode.PROPOSE,
            ),
        ),
        neighborhood_assessor=assessor,
        log_sink=sink,
    ) as runtime:
        s0 = runtime.initial_state(run_id="run-assess-trace")
        s1 = runtime.handle_reply(s0, "강남역 30분")
        assert s1.last_result is not None
        k1 = candidate_key(s1.last_result.candidates[0])
        k2 = candidate_key(s1.last_result.candidates[1])
        k3 = candidate_key(s1.last_result.candidates[2])

        # 1. Cold READY (miss)
        s_c1 = runtime.select_candidate(s1, k1)
        s_c1 = runtime.assess_neighborhood(s_c1)
        assert s_c1.neighborhood_assessment.status is NeighborhoodAssessmentStatus.READY

        # 2. Warm READY (SQLite cache hit after closing and re-selecting)
        s_c1_re = runtime.select_candidate(runtime.select_candidate(s_c1, None), k1)
        s_c1_hit = runtime.assess_neighborhood(s_c1_re)
        assert s_c1_hit.neighborhood_assessment.status is NeighborhoodAssessmentStatus.READY

        # 3. Handled NeighborhoodAssessmentError (invalid JSON)
        s_c2 = runtime.select_candidate(s_c1_hit, k2)
        s_c2_err = runtime.assess_neighborhood(s_c2)
        assert s_c2_err.neighborhood_assessment.status is NeighborhoodAssessmentStatus.FAILED

        # 4. UNAVAILABLE (returns None)
        assessor.mode = "unavailable"
        s_c3 = runtime.select_candidate(s_c2_err, k3)
        s_c3_unavail = runtime.assess_neighborhood(s_c3)
        assert s_c3_unavail.neighborhood_assessment.status is NeighborhoodAssessmentStatus.UNAVAILABLE

        # 5. Unhandled RuntimeError -> logs both neighborhood_assessment(failed) and error(handled=False)
        assessor.mode = "unhandled"
        with pytest.raises(RuntimeError, match="Unexpected assessor crash"):
            runtime.assess_neighborhood(s_c3_unavail)

    assess_evts = [
        r for r in sink.records(run_id="run-assess-trace") if r["event"] == "neighborhood_assessment"
    ]
    assert len(assess_evts) == 5
    miss_evt, hit_evt, handled_err_evt, unavail_evt, unhandled_err_evt = assess_evts

    assert miss_evt["step"] == 2
    assert isinstance(miss_evt["duration_ms"], float) and miss_evt["duration_ms"] >= 0.0
    assert miss_evt["payload"]["cache_hit"] is False
    assert miss_evt["payload"]["outcome"] == "ready"
    assert miss_evt["payload"]["candidate_key"] == [1, "apartment", "jeonse"]
    assert miss_evt["payload"]["dropped_fields"] == [
        {"field": "highlights[1]", "raw_value": "  ", "reason": "blank_item"}
    ]
    assert miss_evt["payload"]["error"] is None

    assert hit_evt["payload"]["cache_hit"] is True
    assert hit_evt["payload"]["outcome"] == "ready"
    assert hit_evt["payload"]["candidate_key"] == [1, "apartment", "jeonse"]
    assert isinstance(hit_evt["duration_ms"], float) and hit_evt["duration_ms"] >= 0.0

    assert handled_err_evt["payload"]["cache_hit"] is False
    assert handled_err_evt["payload"]["outcome"] == "failed"
    assert handled_err_evt["payload"]["candidate_key"] == [2, "apartment", "jeonse"]
    assert handled_err_evt["payload"]["raw_text"] == "{invalid-json-assessment"
    assert handled_err_evt["payload"]["error"]["error_type"] == "NeighborhoodAssessmentError"
    assert "Traceback (most recent call last):" in handled_err_evt["payload"]["error"]["traceback"]
    assert isinstance(handled_err_evt["duration_ms"], float) and handled_err_evt["duration_ms"] >= 0.0

    assert unavail_evt["payload"]["cache_hit"] is False
    assert unavail_evt["payload"]["outcome"] == "unavailable"
    assert unavail_evt["payload"]["candidate_key"] == [3, "apartment", "jeonse"]
    assert unavail_evt["payload"]["error"] is None

    assert unhandled_err_evt["payload"]["cache_hit"] is False
    assert unhandled_err_evt["payload"]["outcome"] == "failed"
    assert unhandled_err_evt["payload"]["candidate_key"] == [3, "apartment", "jeonse"]
    assert unhandled_err_evt["payload"]["error"]["error_type"] == "RuntimeError"
    assert unhandled_err_evt["payload"]["error"]["message"] == "Unexpected assessor crash"
    assert "RuntimeError: Unexpected assessor crash" in unhandled_err_evt["payload"]["error"]["traceback"]


def test_concurrent_background_relaxation_and_streamlit_main_thread_produce_valid_jsonl_in_single_run_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from streamlit.testing.v1 import AppTest

    from optihome.domain import NeighborhoodAssessment, Transaction
    from optihome.ui.map import candidate_marker_tooltip

    log_dir = tmp_path / "concurrent_st_logs"
    monkeypatch.setenv("OPTIHOME_LOG_DIR", str(log_dir))

    worker_started = threading.Event()
    allow_worker_continue = threading.Event()
    geo = GeocodedLocation(query="강남역", lat=37.5, lon=127.03, road_address="강남역")
    work_10 = CommuteConstraint(label="Work", destination_query="강남역", max_travel_minutes=10)

    txs = [
        Transaction(
            housing_type=HousingType.APARTMENT,
            deal=Deal.JEONSE,
            amount_manwon=35_000,
            monthly_rent_manwon=0,
            floor_space=59.5,
            location_id=i,
            precision=Precision.JIBUN,
            lat=37.50,
            lon=127.015 + (i - 1) * 0.004,
            sigungu="서울특별시 강남구 역삼동",
            jibun=str(i),
            road=f"테헤란로 {i}",
            building_name=f"동시성단지 {i}",
            contract_date="2026-10-15",
        )
        for i in range(1, 5)
    ]

    class _AreaRepo:
        def query_transactions_in_area(self, area_geojson: Mapping[str, Any], **_kw: Any) -> list[Transaction]:
            from shapely.geometry import Point, shape

            poly = shape(dict(area_geojson))
            return [tx for tx in txs if poly.contains(Point(tx.lon, tx.lat))]

    class _ConcurrentClassifier:
        def choose_next_topic(self, **_kw: Any) -> QuestionTopic:
            return QuestionTopic.BUDGET

        def choose_relaxation(self, **_kw: Any) -> RelaxationDecision:
            worker_started.set()
            assert allow_worker_continue.wait(timeout=5.0)
            return RelaxationDecision(
                action=RelaxationAction.EXPAND_COMMUTE,
                mode=RelaxationMode.PROPOSE,
            )

    class _ConcurrentLLM:
        def parse_constraints(self, *_a: Any, **_kw: Any) -> ConstraintUpdate:
            return ConstraintUpdate(commute_constraints=(work_10,))

        def parse_relaxation_reply(self, *_a: Any, **_kw: Any) -> RelaxationFeedback:
            return RelaxationFeedback()

        def generate_prompt(self, *, relaxation: Any = None, **_kw: Any) -> str:
            if relaxation is not None:
                return f"Expanded to {len(relaxation.result.candidates)} candidates."
            return "Only 1 candidate found; relaxing in background."

    class _ConcurrentIso:
        def get_isochrone(self, *, max_travel_minutes: int, **_kw: Any) -> dict[str, Any]:
            if max_travel_minutes <= 10:
                return _rect_poly(127.014, 127.016)  # 1 candidate -> TOO_FEW
            return _rect_poly(127.014, 127.028)      # 4 candidates -> TARGET_REACHED

    click_payload: dict[str, Any] = {}
    monkeypatch.setattr("optihome.ui.map.st_folium", lambda *_a, **_kw: dict(click_payload))
    app_path = Path(__file__).resolve().parents[1] / "src" / "optihome" / "app" / "main.py"

    with OptiHomeRuntime(
        cache_path=tmp_path / "concurrent_st_cache.sqlite",
        geocoder=SimpleNamespace(geocode=lambda q: geo if q == "강남역" else None),
        isochrone_provider=_ConcurrentIso(),
        housing_repo=_AreaRepo(),
        llm=_ConcurrentLLM(),
        classifier=_ConcurrentClassifier(),
        neighborhood_assessor=SimpleNamespace(
            assess=lambda cand, **_kw: NeighborhoodAssessment(
                summary=f"Concurrent assessment for {cand.building_name}.",
                highlights=("Subway",),
                concerns=("Traffic",),
            )
        ),
    ) as runtime:
        at = AppTest.from_file(str(app_path))
        at.session_state["runtime"] = runtime
        at.run(timeout=15)
        run_id = at.session_state["wizard_state"].run_id

        # Submit sparse turn -> triggers background worker thread
        at.text_area[0].input("강남역 10분 이내")
        at.button[0].click().run(timeout=15)
        assert not at.exception
        assert at.session_state["wizard_state"].relaxation_status is RelaxationStatus.RUNNING
        assert worker_started.wait(timeout=3.0)

        # While background worker is actively in-flight, drive Streamlit main thread inspection + assessment
        selected_cand = at.session_state["wizard_state"].last_result.candidates[0]
        click_payload["last_object_clicked_tooltip"] = candidate_marker_tooltip(selected_cand)
        click_payload["last_object_clicked"] = {"lat": selected_cand.lat, "lng": selected_cand.lon}
        click_payload["last_object_clicked_count"] = 1
        at.run(timeout=15)
        assert not at.exception

        # Release background relaxation worker concurrently with Streamlit assessment + polling
        allow_worker_continue.set()
        next(b for b in at.button if b.label == "주변 환경 분석 생성").click().run(
            timeout=15
        )
        assert not at.exception

        # Ensure background worker finished and Streamlit polled it cleanly
        deadline = time.monotonic() + 3.0
        while (
            at.session_state["wizard_state"].relaxation_status is RelaxationStatus.RUNNING
            and time.monotonic() < deadline
        ):
            time.sleep(0.02)
            at.run(timeout=15)
            assert not at.exception
        assert at.session_state["wizard_state"].relaxation_status is RelaxationStatus.READY

        # Stress additional concurrent writes from a helper thread alongside main thread to the same file
        extra_errors: list[BaseException] = []
        barrier = threading.Barrier(2)

        def _bg_burst() -> None:
            try:
                barrier.wait(timeout=5.0)
                for idx in range(20):
                    runtime.run_logger.log(
                        run_id=run_id,
                        step=2,
                        event="candidate_selected",
                        payload={"burst_side": "worker", "seq": idx, "pad": "w" * 200},
                    )
            except BaseException as exc:  # noqa: BLE001
                extra_errors.append(exc)

        burst_thread = threading.Thread(target=_bg_burst)
        burst_thread.start()
        barrier.wait(timeout=5.0)
        for idx in range(20):
            runtime.run_logger.log(
                run_id=run_id,
                step=2,
                event="candidate_selected",
                payload={"burst_side": "main", "seq": idx, "pad": "m" * 200},
            )
        burst_thread.join(timeout=5.0)
        assert extra_errors == []

        run_file = runtime.run_logger.file_for_run(run_id)
        assert run_file is not None

    files = list(log_dir.glob("*.jsonl"))
    assert files == [run_file]
    raw_lines = run_file.read_text(encoding="utf-8").splitlines()
    assert len(raw_lines) > 45
    records = [json.loads(line) for line in raw_lines]
    for rec in records:
        assert set(rec.keys()) == {"ts", "run_id", "step", "event", "duration_ms", "payload"}
        assert rec["run_id"] == run_id

    event_names = {rec["event"] for rec in records}
    assert {
        "run_started",
        "turn_started",
        "turn_completed",
        "relaxation_started",
        "relaxation_completed",
        "candidate_selected",
        "neighborhood_assessment",
    } <= event_names

    relax_done = next(r for r in records if r["event"] == "relaxation_completed")
    assert relax_done["payload"]["worker_thread"].startswith("optihome-relax")
    assert relax_done["payload"]["candidate_count"] == 4


def _build_e2e_housing_db(db_path: Path) -> Path:
    locations: list[dict[str, Any]] = []
    transactions: list[dict[str, Any]] = []
    for i in range(1, 13):
        locations.append(
            {
                "id": i,
                "sigungu": "서울특별시 강남구 역삼동",
                "jibun": f"{100 + i}",
                "road": f"테헤란로 {i}",
                "lat": 37.50,
                "lon": 127.015 + (i - 1) * 0.004,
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
                "floor": 7,
                "building_name": f"역삼테스트 {i}",
                "build_year": 2020,
                "contract_date": "2026-10-15",
            }
        )
    # Extra un-geocoded row inside bounding box
    locations.append(
        {
            "id": 99,
            "sigungu": "서울특별시 강남구 역삼동",
            "jibun": "999",
            "road": "미매칭로",
            "lat": 37.50,
            "lon": 127.015,
            "precision": "none",
        }
    )
    transactions.append(
        {
            "location_id": 99,
            "housing_type": "apartment",
            "deal": "jeonse",
            "amount_manwon": 30_000,
            "monthly_rent_manwon": 0,
            "area_m2": 60.0,
            "floor": 2,
            "building_name": "미매칭",
            "build_year": 2020,
            "contract_date": "2026-10-10",
        }
    )
    write_db(str(db_path), pd.DataFrame(locations), pd.DataFrame(transactions))
    return db_path


def test_end_to_end_headless_multiturn_relaxation_and_inspection_jsonl_trace(
    tmp_path: Path,
) -> None:
    db_path = _build_e2e_housing_db(tmp_path / "e2e_housing.sqlite")
    cache_path = tmp_path / "e2e_cache.sqlite"
    log_dir = tmp_path / "e2e_logs"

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
        def geocoding(self, **_kw: Any) -> dict[str, Any]:
            return {"type": "FeatureCollection", "features": []}

    class _FakeTTIso:
        def time_map_geojson(self, *, arrival_searches: list[Any], **_kw: Any) -> dict[str, Any]:
            seconds = arrival_searches[0].travel_time
            if seconds <= 600:
                geom = _rect_poly(127.014, 127.016)  # 1 candidate
            elif seconds <= 1500:
                geom = _rect_poly(127.014, 127.028)  # 4 candidates
            else:
                geom = _rect_poly(127.014, 127.065)  # 12 candidates
            return {"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": geom}]}

    llm_outputs = iter(
        [
            # Turn 1 parse -> TOO_MANY
            json.dumps(
                constraint_update_payload(
                    commute_constraints=[
                        {
                            "label": "Work",
                            "destination_query": "Teheran",
                            "max_travel_minutes": 30,
                            "priority": "required",
                            "transport_mode": "public_transport",
                        }
                    ],
                    budget_max_deposit=50_000,
                    housing_types=["apartment"],
                    deals=["jeonse"],
                    min_floor_space=50.0,
                )
            ),
            # Turn 1 prompt
            "Do you have any additional commute destinations?",
            # Turn 2 parse -> 10m -> TOO_FEW
            json.dumps(
                constraint_update_payload(
                    commute_constraints=[
                        {
                            "label": "Work",
                            "destination_query": "Teheran",
                            "max_travel_minutes": 10,
                            "priority": "required",
                            "transport_mode": "public_transport",
                        }
                    ]
                )
            ),
            # Turn 2 sparse prompt
            "Only 1 home found; exploring options in the background.",
            # Poll relaxation summary prompt
            "Relaxing commute to 25m surfaced 3 more homes (4 total).",
            # Turn 3 accept relaxation
            json.dumps(relaxation_feedback_payload(accept_relaxed=True)),
            # Turn 3 target reached prompt
            "Great, here are your 4 matching homes!",
        ]
    )

    class _FakeGemini:
        def __init__(self) -> None:
            self.models = SimpleNamespace(
                generate_content=lambda **_kw: SimpleNamespace(text=next(llm_outputs))
            )

    assess_outputs = iter(
        [
            SimpleNamespace(
                text=json.dumps(
                    {
                        "summary": "Prime Yeoksam complex close to Teheran-ro.",
                        "highlights": ["Walkable subway", "Quiet interior courtyard"],
                        "concerns": ["Weekday peak avenue traffic"],
                    }
                )
            ),
            RuntimeError("Transient Gemini 503"),
            SimpleNamespace(
                text=json.dumps(
                    {
                        "summary": "Balanced residential pocket near Gangnam.",
                        "highlights": ["Multiple bus lines"],
                        "concerns": ["Older building lobby"],
                    }
                )
            ),
        ]
    )

    class _FakeAssessorGemini:
        def __init__(self) -> None:
            def _gen(**_kw: Any) -> Any:
                item = next(assess_outputs)
                if isinstance(item, Exception):
                    raise item
                return item

            self.models = SimpleNamespace(generate_content=_gen)

    class _FakeJevClient:
        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_a: object) -> None:
            return None

        def system_one(self, *, questions: Any, **_kw: Any) -> Any:
            if "next_topic" in questions:
                return SimpleNamespace(
                    choices={
                        "next_topic": SimpleNamespace(
                            choice="extra_commute",
                            confidence=0.85,
                            probabilities={"extra_commute": 0.85},
                        )
                    }
                )
            return SimpleNamespace(
                choices={
                    "relaxation_action": SimpleNamespace(
                        choice="expand_commute",
                        confidence=0.9,
                        probabilities={"expand_commute": 0.9},
                    ),
                    "relaxation_mode": SimpleNamespace(
                        choice="propose",
                        confidence=0.8,
                        probabilities={"propose": 0.8},
                    ),
                }
            )

    with OptiHomeRuntime(
        cache_path=cache_path,
        housing_db_path=db_path,
        geocoder=FallbackGeocoder(
            (
                NaverGeocoder(client_id="id", client_secret="sec", http_get=naver_http),
                TravelTimeGeocoder(client_factory=lambda: _FakeTTGeo()),
            )
        ),
        isochrone_provider=TravelTimeIsochroneProvider(client_factory=lambda: _FakeTTIso()),
        llm=GeminiLLMClient(client_factory=lambda: _FakeGemini()),
        classifier=JevClassifier(client_factory=lambda: _FakeJevClient()),
        neighborhood_assessor=GeminiNeighborhoodAssessor(
            client_factory=lambda: _FakeAssessorGemini()
        ),
        log_dir=log_dir,
    ) as runtime:
        s0 = runtime.initial_state(run_id="run-e2e-08")
        s1 = runtime.handle_reply(s0, "Teheran 30m, apartment jeonse under 5억, min 50m²")
        assert s1.resolved_outcome is SearchOutcome.TOO_MANY

        s2 = runtime.handle_reply(s1, "Actually make it 10 minutes")
        assert s2.resolved_outcome is SearchOutcome.TOO_FEW
        deadline = time.monotonic() + 3.0
        while s2.relaxation_status is RelaxationStatus.RUNNING and time.monotonic() < deadline:
            time.sleep(0.01)
            s2 = runtime.poll_relaxation(s2)
        assert s2.relaxation_status is RelaxationStatus.READY

        s3 = runtime.handle_reply(s2, "Yes, 25 minutes works")
        assert s3.resolved_outcome is SearchOutcome.TARGET_REACHED
        assert s3.last_result is not None
        assert len(s3.last_result.candidates) == 4

        k1 = candidate_key(s3.last_result.candidates[0])
        k2 = candidate_key(s3.last_result.candidates[1])

        # Inspect & assess Candidate 1 (cache miss)
        s4 = runtime.select_candidate(s3, k1, source=CandidateSelectionSource.RANKED_LIST)
        assert runtime.inspect_candidate(s4) is not None
        s4 = runtime.assess_neighborhood(s4)
        assert s4.neighborhood_assessment.status is NeighborhoodAssessmentStatus.READY

        # Switch to Candidate 2 (transient error -> retry succeeds)
        s4 = runtime.select_candidate(s4, k2, source=CandidateSelectionSource.MAP_PIN)
        s4 = runtime.assess_neighborhood(s4)
        assert s4.neighborhood_assessment.status is NeighborhoodAssessmentStatus.FAILED
        s4 = runtime.assess_neighborhood(s4)
        assert s4.neighborhood_assessment.status is NeighborhoodAssessmentStatus.READY

        # Close and re-select Candidate 1 -> cache hit
        s4 = runtime.select_candidate(s4, None)
        s4 = runtime.select_candidate(s4, k1, source=CandidateSelectionSource.RANKED_LIST)
        s4 = runtime.assess_neighborhood(s4)
        assert s4.neighborhood_assessment.status is NeighborhoodAssessmentStatus.READY
        assert s4.assessment_diagnostics is not None
        assert s4.assessment_diagnostics.cache_hit is True

        run_file = runtime.run_logger.file_for_run("run-e2e-08")
        assert run_file is not None

    files = list(log_dir.glob("*.jsonl"))
    assert files == [run_file]
    raw_text = run_file.read_text(encoding="utf-8")
    assert "coordinates" not in raw_text
    lines = raw_text.splitlines()
    records = [json.loads(line) for line in lines]

    assert all(rec["run_id"] == "run-e2e-08" for rec in records)
    assert all(
        set(rec.keys()) == {"ts", "run_id", "step", "event", "duration_ms", "payload"}
        for rec in records
    )

    timestamps = [datetime.fromisoformat(rec["ts"]) for rec in records]
    assert all(ts.tzinfo is not None for ts in timestamps)
    assert timestamps == sorted(timestamps)

    events = [rec["event"] for rec in records]
    assert events[0] == "run_started"
    for required_evt in (
        "turn_started",
        "llm_call",
        "geocode",
        "isochrone",
        "search_completed",
        "classifier_call",
        "turn_completed",
        "relaxation_started",
        "relaxation_completed",
        "candidate_selected",
        "neighborhood_assessment",
        "error",
    ):
        assert required_evt in events

    # Step 2 captures both Turn 2 search + background relaxation correlated to step=2
    step2_events = [rec["event"] for rec in records if rec["step"] == 2]
    assert "relaxation_started" in step2_events
    assert "relaxation_completed" in step2_events
    assert step2_events.index("relaxation_started") < step2_events.index("relaxation_completed")

    # Step 4 captures full candidate inspection & assessment sequence
    step4_recs = [rec for rec in records if rec["step"] == 4]
    assert [r["event"] for r in step4_recs] == [
        "candidate_selected",
        "neighborhood_assessment",
        "candidate_selected",
        "neighborhood_assessment",
        "error",
        "neighborhood_assessment",
        "candidate_selected",
        "neighborhood_assessment",
    ]
    assert step4_recs[0]["payload"]["selection_source"] == "ranked_list"
    assert step4_recs[1]["payload"]["cache_hit"] is False
    assert step4_recs[1]["payload"]["outcome"] == "ready"
    assert step4_recs[2]["payload"]["selection_source"] == "map_pin"
    assert step4_recs[3]["payload"]["outcome"] == "failed"
    assert step4_recs[3]["payload"]["error"]["error_type"] == "NeighborhoodAssessmentError"
    assert "Transient Gemini 503" in step4_recs[3]["payload"]["error"]["traceback"]
    assert step4_recs[5]["payload"]["outcome"] == "ready"
    assert step4_recs[5]["payload"]["cache_hit"] is False
    assert step4_recs[7]["payload"]["outcome"] == "ready"
    assert step4_recs[7]["payload"]["cache_hit"] is True



