"""Isolated and end-to-end benchmark runners with incremental JSONL persistence and resume."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from optihome.adapters import summarize_classifier_state
from optihome.app.run_logger import InMemoryRunLogSink
from optihome.app.runtime import OptiHomeRuntime
from optihome.benchmarks.models import (
    BenchmarkCase,
    BenchmarkOperation,
    E2ETrialRecord,
    ModelSpec,
    TrialRecord,
    e2e_trial_to_jsonl_line,
    trial_from_jsonl_line,
    trial_to_jsonl_line,
)
from optihome.benchmarks.pricing import ModelPricing, estimate_cost_usd
from optihome.benchmarks.registry import BenchmarkClassifier, build_classifier
from optihome.domain import (
    ClassificationChoiceDiagnostics,
    ClassifierCallDiagnostics,
    QuestionTopic,
    RelaxationAction,
    RelaxationStatus,
    serialize_domain,
)
from optihome.ports import ClassificationError, DiagnosticClassifier
from optihome.scenarios import Scenario

ClassifierFactory = Callable[[ModelSpec], DiagnosticClassifier]
E2EClassifierFactory = Callable[[ModelSpec], BenchmarkClassifier]
ProgressCallback = Callable[[int, int, TrialRecord], None]
RuntimeFactory = Callable[[BenchmarkClassifier, InMemoryRunLogSink], OptiHomeRuntime]


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _serialize_choices(
    choices: Mapping[str, ClassificationChoiceDiagnostics],
) -> dict[str, dict[str, Any]]:
    return {
        name: {
            "question": diag.question,
            "choice": diag.choice,
            "confidence": diag.confidence,
            "probabilities": dict(diag.probabilities),
        }
        for name, diag in choices.items()
    }


def load_trials_jsonl(path: str | Path) -> list[TrialRecord]:
    """Load all ``TrialRecord`` entries from a JSONL file."""
    target = Path(path)
    if not target.exists():
        return []
    records: list[TrialRecord] = []
    with target.open("r", encoding="utf-8") as fh:
        for line in fh:
            stripped = line.strip()
            if stripped:
                records.append(trial_from_jsonl_line(stripped))
    return records


def _make_trial_record(
    *,
    case: BenchmarkCase,
    spec: ModelSpec,
    input_state: dict[str, Any],
    trial_index: int,
    status: str,
    duration_ms: float,
    pricing: Mapping[str, ModelPricing] | None,
    selected_topic: str | None = None,
    selected_action: str | None = None,
    selected_mode: str | None = None,
    choices: dict[str, dict[str, Any]] | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    error_type: str | None = None,
    error_message: str | None = None,
) -> TrialRecord:
    return TrialRecord(
        case_id=case.case_id,
        scenario_id=case.scenario_id,
        archetype=case.archetype,
        style=case.style,
        quirks=case.quirks,
        operation=case.operation,
        available_options=case.available_options,
        input_state=input_state,
        model_label=spec.label,
        provider=spec.provider,
        model_id=spec.model_id,
        model_kind=spec.model_kind,
        trial_index=trial_index,
        timestamp_utc=_utc_now_iso(),
        status=status,
        selected_topic=selected_topic,
        selected_action=selected_action,
        selected_mode=selected_mode,
        choices=choices,
        duration_ms=duration_ms,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        estimated_cost_usd=estimate_cost_usd(
            spec.model_id,
            input_tokens,
            output_tokens,
            pricing_table=pricing,
        ),
        error_type=error_type,
        error_message=error_message,
    )


def _execute_single_trial(
    *,
    case: BenchmarkCase,
    spec: ModelSpec,
    classifier: DiagnosticClassifier,
    trial_index: int,
    pricing: Mapping[str, ModelPricing] | None,
) -> TrialRecord:
    input_state = summarize_classifier_state(
        case.criteria,
        case.candidate_count,
        case.last_user_text,
    )
    start = time.perf_counter()
    try:
        if case.operation is BenchmarkOperation.CHOOSE_NEXT_TOPIC:
            topics = tuple(QuestionTopic(v) for v in case.available_options)
            topic_res = classifier.choose_next_topic_with_diagnostics(
                available_topics=topics,
                criteria=case.criteria,
                candidate_count=case.candidate_count,
                last_user_text=case.last_user_text,
            )
            diag: ClassifierCallDiagnostics = topic_res.diagnostics
            duration_ms = (
                diag.duration_ms
                if diag.duration_ms > 0.0
                else (time.perf_counter() - start) * 1000.0
            )
            return _make_trial_record(
                case=case,
                spec=spec,
                input_state=input_state,
                trial_index=trial_index,
                status="ok",
                duration_ms=duration_ms,
                pricing=pricing,
                selected_topic=topic_res.topic.value,
                choices=_serialize_choices(diag.choices),
                input_tokens=diag.input_tokens,
                output_tokens=diag.output_tokens,
            )

        actions = tuple(RelaxationAction(v) for v in case.available_options)
        relax_res = classifier.choose_relaxation_with_diagnostics(
            available_actions=actions,
            criteria=case.criteria,
            candidate_count=case.candidate_count,
            last_user_text=case.last_user_text,
        )
        diag = relax_res.diagnostics
        duration_ms = (
            diag.duration_ms
            if diag.duration_ms > 0.0
            else (time.perf_counter() - start) * 1000.0
        )
        return _make_trial_record(
            case=case,
            spec=spec,
            input_state=input_state,
            trial_index=trial_index,
            status="ok",
            duration_ms=duration_ms,
            pricing=pricing,
            selected_action=relax_res.decision.action.value,
            selected_mode=relax_res.decision.mode.value,
            choices=_serialize_choices(diag.choices),
            input_tokens=diag.input_tokens,
            output_tokens=diag.output_tokens,
        )
    except ClassificationError as exc:
        err_diag = exc.diagnostics
        duration_ms = (
            err_diag.duration_ms
            if err_diag is not None and err_diag.duration_ms > 0.0
            else (time.perf_counter() - start) * 1000.0
        )
        return _make_trial_record(
            case=case,
            spec=spec,
            input_state=input_state,
            trial_index=trial_index,
            status="error",
            duration_ms=duration_ms,
            pricing=pricing,
            choices=_serialize_choices(err_diag.choices) if err_diag is not None else None,
            input_tokens=err_diag.input_tokens if err_diag is not None else None,
            output_tokens=err_diag.output_tokens if err_diag is not None else None,
            error_type=type(exc).__name__,
            error_message=str(exc),
        )
    except Exception as exc:  # noqa: BLE001 — record unexpected per-trial failure without aborting sweep
        return _make_trial_record(
            case=case,
            spec=spec,
            input_state=input_state,
            trial_index=trial_index,
            status="error",
            duration_ms=(time.perf_counter() - start) * 1000.0,
            pricing=pricing,
            error_type=type(exc).__name__,
            error_message=str(exc),
        )


def run_isolated_benchmark(
    cases: Sequence[BenchmarkCase],
    models: Sequence[ModelSpec],
    *,
    repeats: int = 3,
    output_path: str | Path,
    resume: bool = True,
    pricing: Mapping[str, ModelPricing] | None = None,
    classifier_factory: ClassifierFactory = build_classifier,
    on_progress: ProgressCallback | None = None,
) -> list[TrialRecord]:
    """Run the isolated classifier benchmark across ``cases x models x repeats``."""
    if repeats < 1:
        raise ValueError("repeats must be at least 1.")

    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)

    existing: list[TrialRecord] = load_trials_jsonl(target) if resume and target.exists() else []
    completed_keys: set[tuple[str, str, int]] = {
        (r.case_id, r.model_label, r.trial_index) for r in existing
    }
    mode = "a" if resume and target.exists() else "w"
    total_expected = len(cases) * len(models) * repeats
    records: list[TrialRecord] = list(existing)

    classifiers: dict[str, DiagnosticClassifier] = {}
    with target.open(mode, encoding="utf-8") as fh:
        for spec in models:
            for case in cases:
                for trial_index in range(1, repeats + 1):
                    key = (case.case_id, spec.label, trial_index)
                    if key in completed_keys:
                        continue
                    clf = classifiers.get(spec.label)
                    if clf is None:
                        clf = classifier_factory(spec)
                        classifiers[spec.label] = clf
                    record = _execute_single_trial(
                        case=case,
                        spec=spec,
                        classifier=clf,
                        trial_index=trial_index,
                        pricing=pricing,
                    )
                    fh.write(trial_to_jsonl_line(record) + "\n")
                    fh.flush()
                    records.append(record)
                    completed_keys.add(key)
                    if on_progress is not None:
                        on_progress(len(records), total_expected, record)
    return records


def _default_runtime_factory(
    classifier: BenchmarkClassifier,
    sink: InMemoryRunLogSink,
) -> OptiHomeRuntime:
    return OptiHomeRuntime(classifier=classifier, log_sink=sink)


def run_e2e_benchmark(
    scenarios: Sequence[Scenario],
    models: Sequence[ModelSpec],
    *,
    output_path: str | Path,
    classifier_factory: E2EClassifierFactory = build_classifier,
    runtime_factory: RuntimeFactory = _default_runtime_factory,
    relaxation_poll_timeout_seconds: float = 15.0,
) -> list[E2ETrialRecord]:
    """Run optional end-to-end single-turn ``OptiHomeRuntime`` trials across models."""
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    results: list[E2ETrialRecord] = []

    with target.open("w", encoding="utf-8") as fh:
        for spec in models:
            classifier = classifier_factory(spec)
            sink = InMemoryRunLogSink()
            with runtime_factory(classifier, sink) as runtime:
                for scenario in scenarios:
                    state = runtime.initial_state()
                    start = time.perf_counter()
                    error_message: str | None = None
                    try:
                        next_state = runtime.submit_reply(state, scenario.prompt)
                        deadline = time.perf_counter() + relaxation_poll_timeout_seconds
                        while (
                            next_state.relaxation_status is RelaxationStatus.RUNNING
                            and time.perf_counter() < deadline
                        ):
                            time.sleep(0.05)
                            next_state = runtime.poll_relaxation(next_state)
                        duration_ms = (time.perf_counter() - start) * 1000.0
                        turn_diag = next_state.turn_diagnostics
                        clf_calls = (
                            tuple(serialize_domain(c) for c in turn_diag.classifier_calls)
                            if turn_diag is not None
                            else ()
                        )
                        llm_calls = (
                            tuple(serialize_domain(c) for c in turn_diag.llm_calls)
                            if turn_diag is not None
                            else ()
                        )
                        if next_state.relaxation_diagnostics is not None:
                            clf_calls = clf_calls + tuple(
                                serialize_domain(c)
                                for c in next_state.relaxation_diagnostics.classifier_calls
                            )
                        run_events = sink.records(run_id=state.run_id)
                        status = "error" if next_state.error_message else "ok"
                        error_message = next_state.error_message
                        record = E2ETrialRecord(
                            scenario_id=scenario.id,
                            archetype=scenario.archetype.value,
                            model_label=spec.label,
                            provider=spec.provider,
                            model_id=spec.model_id,
                            model_kind=spec.model_kind,
                            prompt=scenario.prompt,
                            status=status,
                            duration_ms=duration_ms,
                            resolved_outcome=(
                                next_state.resolved_outcome.value
                                if next_state.resolved_outcome is not None
                                else None
                            ),
                            candidate_count=(
                                len(next_state.last_result.candidates)
                                if next_state.last_result is not None
                                else None
                            ),
                            classifier_calls=clf_calls,
                            llm_calls=llm_calls,
                            run_log_events=run_events,
                            timestamp_utc=_utc_now_iso(),
                            error_message=error_message,
                        )
                    except Exception as exc:  # noqa: BLE001 — record per-scenario failure without aborting sweep
                        duration_ms = (time.perf_counter() - start) * 1000.0
                        record = E2ETrialRecord(
                            scenario_id=scenario.id,
                            archetype=scenario.archetype.value,
                            model_label=spec.label,
                            provider=spec.provider,
                            model_id=spec.model_id,
                            model_kind=spec.model_kind,
                            prompt=scenario.prompt,
                            status="error",
                            duration_ms=duration_ms,
                            resolved_outcome=None,
                            candidate_count=None,
                            classifier_calls=(),
                            llm_calls=(),
                            run_log_events=sink.records(run_id=state.run_id),
                            timestamp_utc=_utc_now_iso(),
                            error_message=str(exc),
                        )
                    fh.write(e2e_trial_to_jsonl_line(record) + "\n")
                    fh.flush()
                    results.append(record)
    return results
