"""Tests for JSONL run logging, sinks, thread safety, and lifecycle traces."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from optihome.app.run_logger import (
    InMemoryRunLogSink,
    JsonlFileSink,
    RunLogger,
    resolve_log_dir,
)
from optihome.app.runtime import OptiHomeRuntime
from optihome.app.wizard import INITIAL_WIZARD_PROMPT, WizardController, WizardState
from optihome.domain import (
    Budget,
    CommuteConstraint,
    ConstraintUpdate,
    Deal,
    ErrorDiagnostics,
    GeocodedLocation,
    GeoPoint,
    HousingType,
    Precision,
    Priority,
    QuestionTopic,
    RelaxationAction,
    RelaxationAttempt,
    RelaxationDecision,
    RelaxationFeedback,
    RelaxationMode,
    RelaxationStatus,
    RunContext,
    SearchCriteria,
    SearchOutcome,
    Transaction,
    TransportMode,
    candidate_key,
    serialize_domain,
)
from optihome.ports import ClassificationError, LLMError, NeighborhoodAssessmentError


def test_run_logger_in_memory_sink_emits_uniform_envelope_and_strictly_rejects_bad_payloads() -> None:
    fixed_now = datetime(2026, 11, 30, 4, 33, 51, 123456, tzinfo=UTC)
    sink = InMemoryRunLogSink()
    logger = RunLogger(sink=sink, now_fn=lambda: fixed_now)

    criteria = SearchCriteria(
        commute_constraints=(
            CommuteConstraint(
                label="Work",
                destination_query="강남역",
                max_travel_minutes=30,
                priority=Priority.REQUIRED,
            ),
        ),
        budget=Budget(max_deposit=50_000),
        housing_types=(HousingType.APARTMENT,),
        deals=(Deal.JEONSE,),
        min_floor_space=59.5,
    )
    err_diag = ErrorDiagnostics(
        error_type="RuntimeError",
        error_module="builtins",
        message="boom",
        traceback="Traceback (most recent call last):\nRuntimeError: boom\n",
        run_id="run-1",
        step_number=2,
    )

    line = logger.log(
        run_id="run-1",
        step=2,
        event="turn_completed",
        duration_ms=12.3456,
        payload={
            "criteria": criteria,
            "search_outcome": SearchOutcome.TARGET_REACHED,
            "current_topic": QuestionTopic.BUDGET,
            "error": err_diag,
        },
    )

    assert line is not None
    assert "\n" not in line
    assert sink.lines() == (line,)
    assert sink.run_ids() == ("run-1",)

    records = sink.records()
    assert len(records) == 1
    rec = records[0]
    assert set(rec.keys()) == {"ts", "run_id", "step", "event", "duration_ms", "payload"}
    assert rec["ts"] == fixed_now.isoformat()
    assert rec["run_id"] == "run-1"
    assert rec["step"] == 2
    assert rec["event"] == "turn_completed"
    assert rec["duration_ms"] == 12.346
    assert rec["payload"] == {
        "criteria": serialize_domain(criteria),
        "search_outcome": "target_reached",
        "current_topic": "budget",
        "error": serialize_domain(err_diag),
    }

    parsed = json.loads(line)
    assert parsed == rec

    # Strict in-memory sink fails immediately on unserializable objects, bytes, or non-finite floats
    with pytest.raises(TypeError):
        logger.log(run_id="run-1", step=2, event="turn_completed", payload={"bad": object()})

    with pytest.raises(TypeError):
        logger.log(run_id="run-1", step=2, event="turn_completed", payload={"raw": b"bytes"})

    with pytest.raises(ValueError, match="non-finite"):
        logger.log(run_id="run-1", step=2, event="turn_completed", duration_ms=float("nan"))

    with pytest.raises(ValueError, match="non-finite"):
        logger.log(run_id="run-1", step=2, event="turn_completed", duration_ms=float("inf"))

    # Also verify log_error helper uses canonical ErrorDiagnostics fields
    run_ctx = RunContext(run_id="run-1", step_number=3)
    try:
        raise ValueError("bad input")
    except ValueError as exc:
        err = ErrorDiagnostics.from_exception(exc, run_context=run_ctx)
    logger.log_error(
        run_id="run-1",
        step=3,
        error=err,
        operation="wizard_turn",
        handled=True,
        duration_ms=4.5,
    )
    err_rec = sink.records()[-1]
    assert err_rec["event"] == "error"
    assert err_rec["step"] == 3
    assert err_rec["duration_ms"] == 4.5
    assert err_rec["payload"]["error_type"] == "ValueError"
    assert err_rec["payload"]["message"] == "bad input"
    assert err_rec["payload"]["operation"] == "wizard_turn"
    assert err_rec["payload"]["handled"] is True
    assert "Traceback (most recent call last):" in err_rec["payload"]["traceback"]


def test_resolve_log_dir_uses_default_env_var_and_explicit_precedence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPTIHOME_LOG_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    assert resolve_log_dir() == Path("logs")

    env_dir = tmp_path / "env_logs"
    monkeypatch.setenv("OPTIHOME_LOG_DIR", str(env_dir))
    assert resolve_log_dir() == env_dir

    explicit_dir = tmp_path / "explicit_logs"
    assert resolve_log_dir(explicit_dir) == explicit_dir


def test_jsonl_file_sink_writes_one_flushed_file_per_run_id_and_rotates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPTIHOME_LOG_DIR", raising=False)
    monkeypatch.chdir(tmp_path)

    timestamps = iter(
        [
            datetime(2026, 11, 30, 5, 0, 0, tzinfo=UTC),
            datetime(2026, 11, 30, 5, 0, 5, tzinfo=UTC),
            datetime(2026, 11, 30, 5, 0, 10, tzinfo=UTC),
            datetime(2026, 11, 30, 5, 0, 15, tzinfo=UTC),
        ]
    )
    logger = RunLogger(now_fn=lambda: next(timestamps))
    try:
        logger.log(run_id="run-alpha", step=1, event="run_started", payload={"ok": True})
        alpha_file = logger.file_for_run("run-alpha")
        assert alpha_file is not None
        assert alpha_file.parent == Path("logs")
        assert alpha_file.name == "20261130T050000Z_run-alpha.jsonl"
        assert alpha_file.exists()

        # Flushed after every line: readable on disk before close()
        lines_before_second = alpha_file.read_text(encoding="utf-8").splitlines()
        assert len(lines_before_second) == 1
        assert json.loads(lines_before_second[0])["event"] == "run_started"

        # Second event for the same run_id appends to the exact same file
        logger.log(run_id="run-alpha", step=1, event="turn_started", payload={"user_text": "hi"})
        lines_after_second = alpha_file.read_text(encoding="utf-8").splitlines()
        assert len(lines_after_second) == 2
        assert json.loads(lines_after_second[1])["event"] == "turn_started"

        # Distinct run_id creates a separate file
        logger.log(run_id="run-beta", step=1, event="run_started", payload={"ok": True})
        beta_file = logger.file_for_run("run-beta")
        assert beta_file is not None
        assert beta_file != alpha_file
        assert beta_file.name == "20261130T050010Z_run-beta.jsonl"
        assert len(list((tmp_path / "logs").glob("*.jsonl"))) == 2

        # Closing a single run releases its open file handle while keeping other runs writable
        logger.close_run("run-alpha")
        logger.log(run_id="run-beta", step=1, event="turn_started", payload={"user_text": "next"})
        assert len(beta_file.read_text(encoding="utf-8").splitlines()) == 2
    finally:
        logger.close()
        logger.close()  # idempotent


def test_jsonl_file_sink_thread_safe_concurrent_writes(tmp_path: Path) -> None:
    sink = JsonlFileSink(log_dir=tmp_path / "concurrent_logs")
    logger = RunLogger(sink=sink)
    worker_count = 8
    events_per_worker = 25
    barrier = threading.Barrier(worker_count)
    errors: list[BaseException] = []

    def _worker(worker_idx: int) -> None:
        try:
            barrier.wait(timeout=5.0)
            for seq in range(events_per_worker):
                logger.log(
                    run_id="shared-run",
                    step=worker_idx + 1,
                    event="turn_completed",
                    duration_ms=float(seq),
                    payload={"worker": worker_idx, "seq": seq, "note": "x" * 120},
                )
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(worker_count)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10.0)
    logger.close()

    assert errors == []
    log_file = logger.file_for_run("shared-run")
    assert log_file is not None
    raw_lines = log_file.read_text(encoding="utf-8").splitlines()
    assert len(raw_lines) == worker_count * events_per_worker
    decoded = [json.loads(line) for line in raw_lines]
    assert all(rec["run_id"] == "shared-run" for rec in decoded)
    pairs = {(rec["payload"]["worker"], rec["payload"]["seq"]) for rec in decoded}
    assert len(pairs) == worker_count * events_per_worker


def test_jsonl_file_sink_best_effort_swallows_write_and_serialization_errors(
    tmp_path: Path,
) -> None:
    blocker_file = tmp_path / "not_a_directory"
    blocker_file.write_text("occupied", encoding="utf-8")

    logger = RunLogger(log_dir=blocker_file)
    # Write failure (log_dir is a regular file) must not raise
    assert logger.log(run_id="run-fail", step=1, event="run_started", payload={"a": 1}) is None
    # Serialization failure in non-strict live mode must also not raise
    assert (
        logger.log(run_id="run-fail", step=1, event="run_started", payload={"bad": object()})
        is None
    )
    logger.close()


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
            lat=37.50,
            lon=127.015 + (i - 1) * 0.004,
            sigungu="서울특별시 강남구 역삼동",
            jibun=f"{100 + i}",
            road=f"테헤란로 {i}",
            building_name=f"테스트아파트 {i}",
            contract_date="2026-10-15",
        )
        for i in range(1, count + 1)
    ]


class _StubGeocoder:
    def __init__(self, mapping: Mapping[str, GeocodedLocation | None]) -> None:
        self._mapping = dict(mapping)

    def geocode(self, query: str) -> GeocodedLocation | None:
        return self._mapping.get(query)


class _StubIsochrone:
    def __init__(self, polygons: Mapping[int, dict[str, Any]]) -> None:
        self._polygons = dict(polygons)

    def get_isochrone(
        self,
        point: GeoPoint,
        max_travel_minutes: int,
        transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT,
    ) -> dict[str, Any]:
        _ = point, transport_mode
        return dict(self._polygons[max_travel_minutes])


class _StubRepo:
    def __init__(self, transactions: Sequence[Transaction]) -> None:
        self._transactions = list(transactions)

    def query_transactions_in_area(
        self,
        area_geojson: Mapping[str, Any],
        *,
        housing_types: Sequence[HousingType] | None = None,
        deals: Sequence[Deal] | None = None,
    ) -> list[Transaction]:
        from shapely.geometry import Point, shape

        poly = shape(dict(area_geojson))
        return [
            tx
            for tx in self._transactions
            if poly.contains(Point(tx.lon, tx.lat))
            and (housing_types is None or tx.housing_type in housing_types)
            and (deals is None or tx.deal in deals)
        ]


class _StubLLM:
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
        _ = criteria, last_user_text
        if relaxation is not None:
            return f"Relaxed (+{relaxation.additional_candidates}, total={candidate_count})"
        if topic is not None:
            return f"Ask {topic.value}"
        return f"Done {outcome.value if outcome else 'none'} ({candidate_count})"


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
        return RelaxationDecision(
            action=available_actions[0],
            mode=RelaxationMode.PROPOSE,
        )


_LIFECYCLE_EVENTS = frozenset(
    {"run_started", "run_reset", "turn_started", "turn_completed", "error"}
)


def _lifecycle_records(records: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    return [rec for rec in records if rec["event"] in _LIFECYCLE_EVENTS]


def _poll_until_settled(runtime: OptiHomeRuntime, state: WizardState) -> WizardState:
    deadline = time.monotonic() + 3.0
    while state.relaxation_status is RelaxationStatus.RUNNING and time.monotonic() < deadline:
        time.sleep(0.01)
        state = runtime.poll_relaxation(state)
    return state


def test_headless_runtime_multiturn_and_start_over_emits_distinct_jsonl_runs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log_dir = tmp_path / "trace_logs"
    monkeypatch.setenv("OPTIHOME_LOG_DIR", str(log_dir))

    geo = GeocodedLocation(query="강남역", lat=37.5, lon=127.03, road_address="강남역")
    work_30 = CommuteConstraint(
        label="Work",
        destination_query="강남역",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    work_10 = CommuteConstraint(
        label="Work",
        destination_query="강남역",
        max_travel_minutes=10,
        priority=Priority.REQUIRED,
    )

    llm = _StubLLM(
        updates=[
            ConstraintUpdate(budget_max_deposit=50_000),  # Pre-commute
            ConstraintUpdate(commute_constraints=(work_30,)),  # 12 candidates -> TOO_MANY
            ConstraintUpdate(commute_constraints=(work_10,)),  # 1 candidate -> TOO_FEW
            ConstraintUpdate(commute_constraints=(work_30,)),  # Run 2 turn -> TOO_MANY
        ],
        feedbacks=[RelaxationFeedback(accept_relaxed=True)],
    )
    with OptiHomeRuntime(
        cache_path=tmp_path / "cache.sqlite",
        geocoder=_StubGeocoder({"강남역": geo}),
        isochrone_provider=_StubIsochrone(
            {
                10: _rect_poly(127.014, 127.016),  # 1 candidate
                25: _rect_poly(127.014, 127.028),  # 4 candidates
                30: _rect_poly(127.014, 127.065),  # 12 candidates
            }
        ),
        housing_repo=_StubRepo(_sample_transactions(12)),
        llm=llm,
        classifier=_StubClassifier(),
    ) as runtime:
        s0 = runtime.initial_state()
        run1_id = s0.run_id

        # Turn 1: pre-commute
        s1 = runtime.handle_reply(s0, "전세 보증금 5억 이하로 보고 싶어요")
        assert s1.resolved_outcome is None

        # Turn 2: TOO_MANY
        s2 = runtime.handle_reply(s1, "강남역 30분 이내")
        assert s2.resolved_outcome is SearchOutcome.TOO_MANY

        # Turn 3: TOO_FEW + background relaxation
        s3 = runtime.handle_reply(s2, "강남역 10분 이내로 좁혀주세요")
        assert s3.resolved_outcome is SearchOutcome.TOO_FEW
        s3 = _poll_until_settled(runtime, s3)
        assert s3.relaxation_status is RelaxationStatus.READY

        # Turn 4: accept relaxation -> TARGET_REACHED
        s4 = runtime.handle_reply(s3, "25분으로 완화할게요")
        assert s4.resolved_outcome is SearchOutcome.TARGET_REACHED

        # "Start over" resets session and rotates run_id
        s_reset = runtime.reset_session(s4)
        run2_id = s_reset.run_id
        assert run2_id != run1_id

        # Turn 1 of new session
        s5 = runtime.handle_reply(s_reset, "다시 강남역 30분 이내로 찾아주세요")
        assert s5.resolved_outcome is SearchOutcome.TOO_MANY

    files = sorted(log_dir.glob("*.jsonl"))
    assert len(files) == 2

    run1_file = runtime.run_logger.file_for_run(run1_id)
    run2_file = runtime.run_logger.file_for_run(run2_id)
    assert run1_file is not None and run2_file is not None
    assert run1_file != run2_file
    assert run1_file.name.endswith(f"_{run1_id}.jsonl")
    assert run2_file.name.endswith(f"_{run2_id}.jsonl")

    run1_records = [json.loads(line) for line in run1_file.read_text(encoding="utf-8").splitlines()]
    run2_records = [json.loads(line) for line in run2_file.read_text(encoding="utf-8").splitlines()]

    for rec in run1_records + run2_records:
        assert set(rec.keys()) == {"ts", "run_id", "step", "event", "duration_ms", "payload"}
        assert datetime.fromisoformat(rec["ts"]).tzinfo is not None

    assert all(rec["run_id"] == run1_id for rec in run1_records)
    assert all(rec["run_id"] == run2_id for rec in run2_records)

    run1_lifecycle = _lifecycle_records(run1_records)
    run2_lifecycle = _lifecycle_records(run2_records)

    assert [rec["event"] for rec in run1_lifecycle] == [
        "run_started",
        "turn_started",
        "turn_completed",
        "turn_started",
        "turn_completed",
        "turn_started",
        "turn_completed",
        "turn_started",
        "turn_completed",
        "run_reset",
    ]
    assert {"llm_call", "classifier_call", "geocode", "isochrone", "search_completed"} <= {
        rec["event"] for rec in run1_records
    }
    assert run1_lifecycle[0]["step"] == 1
    assert run1_lifecycle[0]["duration_ms"] is None
    assert run1_lifecycle[0]["payload"]["initial_prompt"] == INITIAL_WIZARD_PROMPT
    assert run1_lifecycle[0]["payload"]["criteria"] == serialize_domain(s0.criteria)

    # Turn 1 (pre-commute): full user text, canonical criteria, None outcomes, prompt
    t1_start, t1_done = run1_lifecycle[1], run1_lifecycle[2]
    assert t1_start["step"] == 1
    assert t1_start["payload"]["user_text"] == "전세 보증금 5억 이하로 보고 싶어요"
    assert t1_done["step"] == 1
    assert isinstance(t1_done["duration_ms"], float) and t1_done["duration_ms"] >= 0.0
    assert t1_done["payload"]["status"] == "ok"
    assert t1_done["payload"]["user_text"] == "전세 보증금 5억 이하로 보고 싶어요"
    assert t1_done["payload"]["criteria"] == serialize_domain(s1.criteria)
    assert t1_done["payload"]["search_outcome"] is None
    assert t1_done["payload"]["resolved_outcome"] is None
    assert t1_done["payload"]["assistant_prompt"] == s1.current_prompt
    assert t1_done["payload"]["next_step"] == 2

    # Turn 4 (TARGET_REACHED): SearchOutcome and criteria snapshot
    t4_done = run1_lifecycle[8]
    assert t4_done["step"] == 4
    assert t4_done["payload"]["search_outcome"] == "target_reached"
    assert t4_done["payload"]["resolved_outcome"] == "target_reached"
    assert t4_done["payload"]["candidate_count"] == 4
    assert t4_done["payload"]["criteria"] == serialize_domain(s4.criteria)

    # run_reset on old run links new_run_id
    reset_rec = run1_lifecycle[9]
    assert reset_rec["step"] == 5
    assert reset_rec["payload"]["new_run_id"] == run2_id
    assert reset_rec["payload"]["resolved_outcome"] == "target_reached"

    # Run 2 starts cleanly with run_started linking previous_run_id
    assert [rec["event"] for rec in run2_lifecycle] == [
        "run_started",
        "turn_started",
        "turn_completed",
    ]
    assert run2_lifecycle[0]["payload"]["previous_run_id"] == run1_id
    assert run2_lifecycle[2]["payload"]["search_outcome"] == "too_many"


def test_runtime_lazily_emits_run_started_for_external_initial_state_and_rejects_bad_wiring(
    tmp_path: Path,
) -> None:
    sink = InMemoryRunLogSink()
    with pytest.raises(ValueError, match="run_logger"):
        OptiHomeRuntime(
            cache_path=tmp_path / "bad_wire.sqlite",
            log_sink=sink,
            run_logger=RunLogger(sink=sink),
        )

    geo = GeocodedLocation(query="강남역", lat=37.5, lon=127.03)
    work = CommuteConstraint(label="Work", destination_query="강남역", max_travel_minutes=30)
    with OptiHomeRuntime(
        cache_path=tmp_path / "cold.sqlite",
        geocoder=_StubGeocoder({"강남역": geo}),
        isochrone_provider=_StubIsochrone({30: _rect_poly(127.014, 127.065)}),
        housing_repo=_StubRepo(_sample_transactions(5)),
        llm=_StubLLM(updates=[ConstraintUpdate(commute_constraints=(work,))]),
        classifier=_StubClassifier(),
        log_sink=sink,
    ) as runtime:
        cold_state = WizardController.initial_state(run_id="cold-boot-1")
        next_state = runtime.submit_reply(cold_state, "강남역 30분")
        assert next_state.resolved_outcome is SearchOutcome.TARGET_REACHED

        events = [rec["event"] for rec in _lifecycle_records(sink.records(run_id="cold-boot-1"))]
        assert events == ["run_started", "turn_started", "turn_completed"]

        # Direct reset of an externally-created state also emits run_started before run_reset
        cold_reset_state = WizardController.initial_state(run_id="cold-boot-2")
        fresh = runtime.reset_session(cold_reset_state)
        assert [rec["event"] for rec in sink.records(run_id="cold-boot-2")] == [
            "run_started",
            "run_reset",
        ]
        assert [rec["event"] for rec in sink.records(run_id=fresh.run_id)] == ["run_started"]


def test_runtime_logs_caught_and_unhandled_errors_with_full_tracebacks(
    tmp_path: Path,
) -> None:
    sink = InMemoryRunLogSink()
    geo = GeocodedLocation(query="강남역", lat=37.5, lon=127.03, road_address="강남역")
    bad_dest = CommuteConstraint(label="Work", destination_query="없는장소", max_travel_minutes=30)
    ok_dest = CommuteConstraint(label="Work", destination_query="강남역", max_travel_minutes=15)

    class _ErrorModeLLM:
        def __init__(self) -> None:
            self.mode = "bad_dest"

        def parse_constraints(
            self,
            user_text: str,
            *,
            current_criteria: SearchCriteria,
            current_topic: QuestionTopic | None,
        ) -> ConstraintUpdate:
            _ = user_text, current_criteria, current_topic
            if self.mode == "bad_dest":
                return ConstraintUpdate(commute_constraints=(bad_dest,), budget_max_deposit=45_000)
            if self.mode == "llm_error":
                raise LLMError("Gemini rate limit exceeded")
            if self.mode == "unhandled":
                try:
                    raise KeyError("missing_key")
                except KeyError as cause:
                    raise RuntimeError("unexpected parser crash") from cause
            return ConstraintUpdate(commute_constraints=(ok_dest,))

        def parse_relaxation_reply(
            self,
            *_args: Any,
            **_kwargs: Any,
        ) -> RelaxationFeedback:
            return RelaxationFeedback()

        def generate_prompt(self, **_kwargs: Any) -> str:
            return "Next prompt"

    class _FailingClassifier:
        def choose_next_topic(self, **_kwargs: Any) -> QuestionTopic:
            return QuestionTopic.BUDGET

        def choose_relaxation(self, **_kwargs: Any) -> RelaxationDecision:
            raise ClassificationError("Jev circuit open")

    class _FailingAssessor:
        def __init__(self) -> None:
            self.unhandled = False

        def assess(self, *_args: Any, **_kwargs: Any) -> Any:
            if self.unhandled:
                raise RuntimeError("Unexpected assessor boom")
            raise NeighborhoodAssessmentError("Assessor HTTP 503")

    llm = _ErrorModeLLM()
    assessor = _FailingAssessor()

    with OptiHomeRuntime(
        cache_path=tmp_path / "err_cache.sqlite",
        geocoder=_StubGeocoder({"강남역": geo}),
        isochrone_provider=_StubIsochrone({15: _rect_poly(127.014, 127.016)}),
        housing_repo=_StubRepo(_sample_transactions(1)),
        llm=llm,
        classifier=_FailingClassifier(),
        neighborhood_assessor=assessor,
        log_sink=sink,
    ) as runtime:
        s0 = runtime.initial_state(run_id="run-err-trace")

        # 1. DestinationNotFoundError caught in WizardController
        s_geo_err = runtime.handle_reply(s0, "없는장소 30분 4.5억")
        assert s_geo_err.error_diagnostics is not None
        assert s_geo_err.criteria.budget.max_deposit == 45_000

        records = _lifecycle_records(sink.records(run_id="run-err-trace"))
        assert [r["event"] for r in records] == [
            "run_started",
            "turn_started",
            "error",
            "turn_completed",
        ]
        geo_err_rec = records[2]
        assert geo_err_rec["step"] == 1
        assert geo_err_rec["payload"]["error_type"] == "DestinationNotFoundError"
        assert geo_err_rec["payload"]["handled"] is True
        assert geo_err_rec["payload"]["operation"] == "wizard_turn"
        assert geo_err_rec["payload"]["user_text"] == "없는장소 30분 4.5억"
        assert "Traceback (most recent call last):" in geo_err_rec["payload"]["traceback"]
        assert records[3]["payload"]["status"] == "error"

        # 2. Recoverable LLMError caught by submit_reply emits error once plus turn_completed(status="error")
        sink.clear()
        llm.mode = "llm_error"
        s_llm_err = runtime.submit_reply(s0, "어디든 좋아요")
        assert s_llm_err.error_message == "답변을 처리하지 못했어요: Gemini rate limit exceeded"
        llm_records = _lifecycle_records(sink.records(run_id="run-err-trace"))
        assert [r["event"] for r in llm_records] == ["turn_started", "error", "turn_completed"]
        assert llm_records[1]["payload"]["error_type"] == "LLMError"
        assert llm_records[1]["payload"]["message"] == "Gemini rate limit exceeded"
        assert llm_records[1]["payload"]["handled"] is True
        assert "Traceback (most recent call last):" in llm_records[1]["payload"]["traceback"]
        assert llm_records[2]["payload"]["status"] == "error"
        assert llm_records[2]["payload"]["error_message"] == s_llm_err.error_message

        # 3. Unhandled RuntimeError with chained cause in handle_reply AND submit_reply logs & re-raises
        sink.clear()
        llm.mode = "unhandled"
        with pytest.raises(RuntimeError, match="unexpected parser crash"):
            runtime.handle_reply(s0, "boom 1")
        unhandled_recs = _lifecycle_records(sink.records(run_id="run-err-trace"))
        assert [r["event"] for r in unhandled_recs] == ["turn_started", "error"]
        assert unhandled_recs[1]["payload"]["error_type"] == "RuntimeError"
        assert unhandled_recs[1]["payload"]["cause_type"] == "KeyError"
        assert unhandled_recs[1]["payload"]["cause_message"] == "'missing_key'"
        assert unhandled_recs[1]["payload"]["handled"] is False
        assert "KeyError: 'missing_key'" in unhandled_recs[1]["payload"]["traceback"]

        sink.clear()
        with pytest.raises(RuntimeError, match="unexpected parser crash"):
            runtime.submit_reply(s0, "boom 2")
        sub_err_recs = _lifecycle_records(sink.records(run_id="run-err-trace"))
        assert [r["event"] for r in sub_err_recs] == [
            "turn_started",
            "error",
        ]
        assert sub_err_recs[1]["payload"]["handled"] is False

        # 4. Direct capture_reply_error logs once
        sink.clear()
        try:
            raise ValueError("manual error")
        except ValueError as direct_exc:
            runtime.capture_reply_error(s0, direct_exc)
        assert [r["event"] for r in sink.records(run_id="run-err-trace")] == ["error"]
        assert sink.records(run_id="run-err-trace")[0]["payload"]["error_type"] == "ValueError"

        # 5. Background relaxation failure via poll_relaxation + NeighborhoodAssessmentError + unhandled assess
        sink.clear()
        llm.mode = "ok"
        s_ok = runtime.handle_reply(s0, "강남역 15분")
        assert s_ok.resolved_outcome is SearchOutcome.TOO_FEW
        settled = _poll_until_settled(runtime, s_ok)
        assert settled.relaxation_status is RelaxationStatus.FAILED

        poll_recs = _lifecycle_records(sink.records(run_id="run-err-trace"))
        assert [r["event"] for r in poll_recs] == ["turn_started", "turn_completed", "error"]
        assert poll_recs[2]["step"] == 1  # Originating step of the relaxation job
        assert poll_recs[2]["payload"]["error_type"] == "ClassificationError"
        assert poll_recs[2]["payload"]["operation"] == "poll_relaxation"
        assert poll_recs[2]["payload"]["handled"] is True
        assert "Jev circuit open" in poll_recs[2]["payload"]["traceback"]

        assert settled.last_result is not None
        selected = runtime.select_candidate(settled, candidate_key(settled.last_result.candidates[0]))

        sink.clear()
        failed_assess = runtime.assess_neighborhood(selected)
        assert failed_assess.error_diagnostics is not None
        assess_err_recs = _lifecycle_records(sink.records(run_id="run-err-trace"))
        assert [r["event"] for r in assess_err_recs] == ["error"]
        assert assess_err_recs[0]["step"] == 2
        assert assess_err_recs[0]["payload"]["error_type"] == "NeighborhoodAssessmentError"
        assert assess_err_recs[0]["payload"]["operation"] == "assess_neighborhood"
        assert assess_err_recs[0]["payload"]["handled"] is True
        assert "Assessor HTTP 503" in assess_err_recs[0]["payload"]["traceback"]

        sink.clear()
        assessor.unhandled = True
        with pytest.raises(RuntimeError, match="Unexpected assessor boom"):
            runtime.assess_neighborhood(selected)
        unhandled_assess_recs = _lifecycle_records(sink.records(run_id="run-err-trace"))
        assert [r["event"] for r in unhandled_assess_recs] == ["error"]
        assert unhandled_assess_recs[0]["payload"]["error_type"] == "RuntimeError"
        assert unhandled_assess_recs[0]["payload"]["handled"] is False


def test_live_streamlit_session_survives_unwritable_log_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from streamlit.testing.v1 import AppTest

    blocker_file = tmp_path / "unwritable_log_dir"
    blocker_file.write_text("not a dir", encoding="utf-8")
    monkeypatch.setenv("OPTIHOME_LOG_DIR", str(blocker_file))
    monkeypatch.setattr("optihome.ui.map.st_folium", lambda *_args, **_kwargs: {})

    app_path = Path(__file__).resolve().parents[1] / "src" / "optihome" / "app" / "main.py"
    geo = GeocodedLocation(query="강남역", lat=37.5, lon=127.03, road_address="강남역")
    work = CommuteConstraint(label="Work", destination_query="강남역", max_travel_minutes=30)

    with OptiHomeRuntime(
        cache_path=tmp_path / "st_cache.sqlite",
        geocoder=_StubGeocoder({"강남역": geo}),
        isochrone_provider=_StubIsochrone({30: _rect_poly(127.014, 127.065)}),
        housing_repo=_StubRepo(_sample_transactions(5)),
        llm=_StubLLM(updates=[ConstraintUpdate(commute_constraints=(work,))]),
        classifier=_StubClassifier(),
    ) as runtime:
        at = AppTest.from_file(str(app_path))
        at.session_state["runtime"] = runtime
        at.run(timeout=15)
        assert not at.exception
        initial_run_id = at.session_state["wizard_state"].run_id

        at.text_area[0].input("강남역 30분 이내")
        at.button[0].click().run(timeout=15)
        assert not at.exception
        assert any(
            "optihome-result-summary" in h.value and "후보 단지" in h.value and "5곳" in h.value
            for h in at.html
        )

        next(b for b in at.button if b.label == "처음부터 다시").click().run(timeout=15)
        assert not at.exception
        assert at.session_state["wizard_state"].run_id != initial_run_id
