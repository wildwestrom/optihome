"""Tests for the decision-model vs. LLM benchmark harness, cases, pricing, and reporting."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import pytest

from optihome.benchmarks import (
    BenchmarkOperation,
    ModelKind,
    ModelPricing,
    ModelSpec,
    estimate_cost_usd,
    generate_benchmark_cases,
    generate_report,
    load_cases_jsonl,
    load_trials_jsonl,
    run_isolated_benchmark,
    save_cases_jsonl,
)
from optihome.benchmarks.cli import main as benchmarks_cli_main
from optihome.domain import (
    ClassificationChoiceDiagnostics,
    ClassifierCallDiagnostics,
    QuestionTopic,
    RelaxationAction,
    RelaxationDecision,
    RelaxationMode,
    SearchCriteria,
    applicable_relaxation_actions,
)
from optihome.ports import (
    ClassificationError,
    RelaxationClassificationResult,
    TopicClassificationResult,
)
from optihome.scenarios import SEOUL_LANDMARKS, WorkplacePool


def _landmark_pool() -> WorkplacePool:
    return WorkplacePool(juso_workplaces=(), landmarks=SEOUL_LANDMARKS)


class _StubClassifier:
    def __init__(
        self,
        *,
        model: str,
        duration_ms: float,
        input_tokens: int,
        output_tokens: int,
        confidence: float | None,
        fail_on_case_index: int | None = None,
        pick_index: int = 0,
    ) -> None:
        self._model = model
        self._duration_ms = duration_ms
        self._input_tokens = input_tokens
        self._output_tokens = output_tokens
        self._confidence = confidence
        self._fail_on_case_index = fail_on_case_index
        self._pick_index = pick_index
        self.call_count = 0

    @property
    def model(self) -> str:
        return self._model

    def choose_next_topic_with_diagnostics(
        self,
        *,
        available_topics: Sequence[QuestionTopic],
        criteria: SearchCriteria,
        candidate_count: int,
        last_user_text: str | None = None,
    ) -> TopicClassificationResult:
        del criteria, candidate_count, last_user_text
        self.call_count += 1
        if self._fail_on_case_index is not None and self.call_count == self._fail_on_case_index:
            raise ClassificationError("simulated failure")
        chosen = available_topics[self._pick_index % len(available_topics)]
        probs = (
            {t.value: (0.8 if t == chosen else 0.2 / max(1, len(available_topics) - 1)) for t in available_topics}
            if self._confidence is not None
            else {}
        )
        return TopicClassificationResult(
            topic=chosen,
            diagnostics=ClassifierCallDiagnostics(
                operation="choose_next_topic",
                model=self._model,
                input_summary={},
                choices={
                    "next_topic": ClassificationChoiceDiagnostics(
                        question="next_topic",
                        choice=chosen.value,
                        confidence=self._confidence,
                        probabilities=probs,
                    )
                },
                duration_ms=self._duration_ms,
                input_tokens=self._input_tokens,
                output_tokens=self._output_tokens,
            ),
        )

    def choose_relaxation_with_diagnostics(
        self,
        *,
        available_actions: Sequence[RelaxationAction],
        criteria: SearchCriteria,
        candidate_count: int,
        last_user_text: str | None = None,
    ) -> RelaxationClassificationResult:
        del criteria, candidate_count, last_user_text
        self.call_count += 1
        if self._fail_on_case_index is not None and self.call_count == self._fail_on_case_index:
            raise ClassificationError("simulated failure")
        action = available_actions[self._pick_index % len(available_actions)]
        mode = RelaxationMode.PROPOSE if self._pick_index % 2 == 0 else RelaxationMode.AUTO_APPLY
        return RelaxationClassificationResult(
            decision=RelaxationDecision(action=action, mode=mode),
            diagnostics=ClassifierCallDiagnostics(
                operation="choose_relaxation",
                model=self._model,
                input_summary={},
                choices={
                    "relaxation_action": ClassificationChoiceDiagnostics(
                        question="relaxation_action",
                        choice=action.value,
                        confidence=self._confidence,
                        probabilities={action.value: 0.9} if self._confidence is not None else {},
                    ),
                    "relaxation_mode": ClassificationChoiceDiagnostics(
                        question="relaxation_mode",
                        choice=mode.value,
                        confidence=self._confidence,
                        probabilities={mode.value: 0.85} if self._confidence is not None else {},
                    ),
                },
                duration_ms=self._duration_ms,
                input_tokens=self._input_tokens,
                output_tokens=self._output_tokens,
            ),
        )


def test_generate_cases_determinism_and_jsonl_roundtrip(tmp_path: Path) -> None:
    pool = _landmark_pool()
    cases_a = generate_benchmark_cases(cases_per_op=8, seed=123, workplace_pool=pool)
    cases_b = generate_benchmark_cases(cases_per_op=8, seed=123, workplace_pool=pool)
    assert cases_a == cases_b
    assert len(cases_a) == 16

    topic_cases = [c for c in cases_a if c.operation is BenchmarkOperation.CHOOSE_NEXT_TOPIC]
    relax_cases = [c for c in cases_a if c.operation is BenchmarkOperation.CHOOSE_RELAXATION]
    assert len(topic_cases) == 8
    assert len(relax_cases) == 8

    for c in topic_cases:
        assert len(c.available_options) >= 2
        assert c.candidate_count >= 25
        assert len(c.criteria.commute_constraints) >= 1

    for c in relax_cases:
        assert len(c.available_options) >= 2
        assert c.candidate_count <= 2
        actual_applicable = {a.value for a in applicable_relaxation_actions(c.criteria)}
        assert set(c.available_options) == actual_applicable

    out_path = tmp_path / "cases.jsonl"
    save_cases_jsonl(cases_a, out_path)
    reloaded = load_cases_jsonl(out_path)
    assert reloaded == cases_a


def test_pricing_estimation() -> None:
    cost_glide = estimate_cost_usd("fastino/GLiDE", input_tokens=1_000_000, output_tokens=0)
    assert cost_glide == pytest.approx(0.04)

    cost_gemini = estimate_cost_usd("gemini-4-hydrogen", input_tokens=1_000, output_tokens=100)
    expected = (1_000 * 1.50 + 100 * 7.50) / 1_000_000
    assert cost_gemini == pytest.approx(expected)

    custom = {"custom-model": ModelPricing(input_usd_per_1m=2.0, output_usd_per_1m=10.0)}
    assert estimate_cost_usd("custom-model", 500, 50, pricing_table=custom) == pytest.approx(
        (500 * 2.0 + 50 * 10.0) / 1_000_000
    )
    assert estimate_cost_usd("unknown-model", 500, 50) is None


def test_isolated_runner_resume_and_report_generation(tmp_path: Path) -> None:
    cases = generate_benchmark_cases(cases_per_op=4, seed=7, workplace_pool=_landmark_pool())
    models = (
        ModelSpec(
            label="fastino-glide",
            provider="fastino",
            model_id="fastino/GLiDE",
            model_kind=ModelKind.DECISION,
        ),
        ModelSpec(
            label="gemini-hydrogen",
            provider="gemini",
            model_id="gemini-4-hydrogen",
            model_kind=ModelKind.LLM,
        ),
    )

    stubs: dict[str, _StubClassifier] = {
        "fastino-glide": _StubClassifier(
            model="fastino/GLiDE",
            duration_ms=85.0,
            input_tokens=300,
            output_tokens=0,
            confidence=0.82,
            pick_index=0,
        ),
        "gemini-hydrogen": _StubClassifier(
            model="gemini-4-hydrogen",
            duration_ms=920.0,
            input_tokens=450,
            output_tokens=18,
            confidence=None,
            fail_on_case_index=3,
            pick_index=1,
        ),
    }

    trials_path = tmp_path / "trials.jsonl"
    first_records = run_isolated_benchmark(
        cases,
        models,
        repeats=2,
        output_path=trials_path,
        resume=True,
        classifier_factory=lambda spec: stubs[spec.label],
    )
    assert len(first_records) == len(cases) * len(models) * 2
    assert any(r.status == "error" for r in first_records)
    assert all(r.estimated_cost_usd is not None for r in first_records if r.status == "ok")

    calls_after_first = {k: v.call_count for k, v in stubs.items()}
    # Re-running with resume=True should perform zero additional classifier calls
    resumed_records = run_isolated_benchmark(
        cases,
        models,
        repeats=2,
        output_path=trials_path,
        resume=True,
        classifier_factory=lambda spec: stubs[spec.label],
    )
    assert len(resumed_records) == len(first_records)
    assert {k: v.call_count for k, v in stubs.items()} == calls_after_first
    assert len(load_trials_jsonl(trials_path)) == len(first_records)

    # Generate Markdown report + PNG charts
    report_dir = tmp_path / "report"
    artifacts = generate_report(trials_path=trials_path, output_dir=report_dir)
    assert artifacts.markdown_path.exists()
    md = artifacts.markdown_path.read_text(encoding="utf-8")
    assert "fastino-glide" in md
    assert "gemini-hydrogen" in md
    assert "USD / 1,000" in md or "1,000" in md

    assert len(artifacts.chart_paths) >= 4
    for chart in artifacts.chart_paths:
        assert chart.exists()
        assert chart.stat().st_size > 1000


def test_benchmarks_cli_generate_and_report(tmp_path: Path) -> None:
    cases_path = tmp_path / "cli_cases.jsonl"
    rc = benchmarks_cli_main(
        [
            "generate",
            "--cases-per-op",
            "3",
            "--seed",
            "99",
            "--output",
            str(cases_path),
            "--landmarks-only",
        ]
    )
    assert rc == 0
    lines = [ln for ln in cases_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) == 6
    first = json.loads(lines[0])
    assert first["schema_version"] == 1
