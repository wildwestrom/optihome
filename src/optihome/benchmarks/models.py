"""Data models and JSONL serialization for decision-model vs. LLM benchmarks."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from optihome.domain import (
    SearchCriteria,
    deserialize_search_criteria,
    serialize_domain,
)

BENCHMARK_SCHEMA_VERSION: int = 1


class ModelKind(StrEnum):
    """High-level model category under test."""

    DECISION = "decision"
    LLM = "llm"


class BenchmarkOperation(StrEnum):
    """Classifier routing operation evaluated by the benchmark."""

    CHOOSE_NEXT_TOPIC = "choose_next_topic"
    CHOOSE_RELAXATION = "choose_relaxation"


@dataclass(frozen=True, slots=True)
class ModelSpec:
    """Declarative specification for one benchmarked model configuration."""

    label: str
    provider: str
    model_id: str
    model_kind: ModelKind


@dataclass(frozen=True, slots=True)
class BenchmarkCase:
    """Frozen input case shared across all benchmarked models."""

    case_id: str
    scenario_id: str
    archetype: str
    style: str
    quirks: tuple[str, ...]
    operation: BenchmarkOperation
    criteria: SearchCriteria
    candidate_count: int
    last_user_text: str
    available_options: tuple[str, ...]
    schema_version: int = BENCHMARK_SCHEMA_VERSION


@dataclass(frozen=True, slots=True)
class TrialRecord:
    """Raw per-trial exploratory record written incrementally to JSONL."""

    case_id: str
    scenario_id: str
    archetype: str
    style: str
    quirks: tuple[str, ...]
    operation: BenchmarkOperation
    available_options: tuple[str, ...]
    input_state: dict[str, Any]
    model_label: str
    provider: str
    model_id: str
    model_kind: ModelKind
    trial_index: int
    timestamp_utc: str
    status: str
    selected_topic: str | None = None
    selected_action: str | None = None
    selected_mode: str | None = None
    choices: dict[str, dict[str, Any]] | None = None
    duration_ms: float = 0.0
    input_tokens: int | None = None
    output_tokens: int | None = None
    estimated_cost_usd: float | None = None
    error_type: str | None = None
    error_message: str | None = None
    schema_version: int = BENCHMARK_SCHEMA_VERSION


@dataclass(frozen=True, slots=True)
class E2ETrialRecord:
    """End-to-end ``OptiHomeRuntime`` single-turn benchmark record."""

    scenario_id: str
    archetype: str
    model_label: str
    provider: str
    model_id: str
    model_kind: ModelKind
    prompt: str
    status: str
    duration_ms: float
    resolved_outcome: str | None
    candidate_count: int | None
    classifier_calls: tuple[dict[str, Any], ...]
    llm_calls: tuple[dict[str, Any], ...]
    run_log_events: tuple[dict[str, Any], ...]
    timestamp_utc: str
    error_message: str | None = None
    schema_version: int = BENCHMARK_SCHEMA_VERSION


def case_to_dict(case: BenchmarkCase) -> dict[str, Any]:
    """Serialize a ``BenchmarkCase`` to a JSON-ready dictionary."""
    return {
        "schema_version": case.schema_version,
        "case_id": case.case_id,
        "scenario_id": case.scenario_id,
        "archetype": case.archetype,
        "style": case.style,
        "quirks": list(case.quirks),
        "operation": case.operation.value,
        "criteria": serialize_domain(case.criteria),
        "candidate_count": case.candidate_count,
        "last_user_text": case.last_user_text,
        "available_options": list(case.available_options),
    }


def case_from_dict(raw: Mapping[str, Any]) -> BenchmarkCase:
    """Deserialize a ``BenchmarkCase`` from a parsed JSON mapping."""
    return BenchmarkCase(
        schema_version=int(raw.get("schema_version", BENCHMARK_SCHEMA_VERSION)),
        case_id=str(raw["case_id"]),
        scenario_id=str(raw["scenario_id"]),
        archetype=str(raw["archetype"]),
        style=str(raw["style"]),
        quirks=tuple(str(x) for x in raw.get("quirks", ())),
        operation=BenchmarkOperation(str(raw["operation"])),
        criteria=deserialize_search_criteria(raw["criteria"]),
        candidate_count=int(raw["candidate_count"]),
        last_user_text=str(raw.get("last_user_text", "")),
        available_options=tuple(str(x) for x in raw["available_options"]),
    )


def case_to_jsonl_line(case: BenchmarkCase) -> str:
    """Encode a ``BenchmarkCase`` as a single JSONL line."""
    return json.dumps(case_to_dict(case), ensure_ascii=False)


def case_from_jsonl_line(line: str) -> BenchmarkCase:
    """Decode a ``BenchmarkCase`` from a single JSONL line."""
    return case_from_dict(json.loads(line))


def trial_to_dict(record: TrialRecord) -> dict[str, Any]:
    """Serialize a ``TrialRecord`` to a JSON-ready dictionary."""
    return {
        "schema_version": record.schema_version,
        "case_id": record.case_id,
        "scenario_id": record.scenario_id,
        "archetype": record.archetype,
        "style": record.style,
        "quirks": list(record.quirks),
        "operation": record.operation.value,
        "available_options": list(record.available_options),
        "input_state": record.input_state,
        "model_label": record.model_label,
        "provider": record.provider,
        "model_id": record.model_id,
        "model_kind": record.model_kind.value,
        "trial_index": record.trial_index,
        "timestamp_utc": record.timestamp_utc,
        "status": record.status,
        "selected_topic": record.selected_topic,
        "selected_action": record.selected_action,
        "selected_mode": record.selected_mode,
        "choices": record.choices,
        "duration_ms": record.duration_ms,
        "input_tokens": record.input_tokens,
        "output_tokens": record.output_tokens,
        "estimated_cost_usd": record.estimated_cost_usd,
        "error_type": record.error_type,
        "error_message": record.error_message,
    }


def trial_from_dict(raw: Mapping[str, Any]) -> TrialRecord:
    """Deserialize a ``TrialRecord`` from a parsed JSON mapping."""
    raw_choices = raw.get("choices")
    choices: dict[str, dict[str, Any]] | None = None
    if isinstance(raw_choices, Mapping):
        choices = {str(k): dict(v) for k, v in raw_choices.items() if isinstance(v, Mapping)}
    return TrialRecord(
        schema_version=int(raw.get("schema_version", BENCHMARK_SCHEMA_VERSION)),
        case_id=str(raw["case_id"]),
        scenario_id=str(raw["scenario_id"]),
        archetype=str(raw["archetype"]),
        style=str(raw["style"]),
        quirks=tuple(str(x) for x in raw.get("quirks", ())),
        operation=BenchmarkOperation(str(raw["operation"])),
        available_options=tuple(str(x) for x in raw.get("available_options", ())),
        input_state=dict(raw["input_state"]) if isinstance(raw.get("input_state"), Mapping) else {},
        model_label=str(raw["model_label"]),
        provider=str(raw["provider"]),
        model_id=str(raw["model_id"]),
        model_kind=ModelKind(str(raw["model_kind"])),
        trial_index=int(raw["trial_index"]),
        timestamp_utc=str(raw["timestamp_utc"]),
        status=str(raw["status"]),
        selected_topic=str(raw["selected_topic"]) if raw.get("selected_topic") is not None else None,
        selected_action=(
            str(raw["selected_action"]) if raw.get("selected_action") is not None else None
        ),
        selected_mode=str(raw["selected_mode"]) if raw.get("selected_mode") is not None else None,
        choices=choices,
        duration_ms=float(raw.get("duration_ms", 0.0)),
        input_tokens=int(raw["input_tokens"]) if raw.get("input_tokens") is not None else None,
        output_tokens=int(raw["output_tokens"]) if raw.get("output_tokens") is not None else None,
        estimated_cost_usd=(
            float(raw["estimated_cost_usd"])
            if raw.get("estimated_cost_usd") is not None
            else None
        ),
        error_type=str(raw["error_type"]) if raw.get("error_type") is not None else None,
        error_message=str(raw["error_message"]) if raw.get("error_message") is not None else None,
    )


def trial_to_jsonl_line(record: TrialRecord) -> str:
    """Encode a ``TrialRecord`` as a single JSONL line."""
    return json.dumps(trial_to_dict(record), ensure_ascii=False)


def trial_from_jsonl_line(line: str) -> TrialRecord:
    """Decode a ``TrialRecord`` from a single JSONL line."""
    return trial_from_dict(json.loads(line))


def e2e_trial_to_jsonl_line(record: E2ETrialRecord) -> str:
    """Encode an ``E2ETrialRecord`` as a single JSONL line."""
    return json.dumps(
        {
            "schema_version": record.schema_version,
            "scenario_id": record.scenario_id,
            "archetype": record.archetype,
            "model_label": record.model_label,
            "provider": record.provider,
            "model_id": record.model_id,
            "model_kind": record.model_kind.value,
            "prompt": record.prompt,
            "status": record.status,
            "duration_ms": record.duration_ms,
            "resolved_outcome": record.resolved_outcome,
            "candidate_count": record.candidate_count,
            "classifier_calls": list(record.classifier_calls),
            "llm_calls": list(record.llm_calls),
            "run_log_events": list(record.run_log_events),
            "timestamp_utc": record.timestamp_utc,
            "error_message": record.error_message,
        },
        ensure_ascii=False,
    )
