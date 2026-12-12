"""Registry and factory for all benchmarked decision models and regular LLMs."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from optihome.adapters import (
    DEFAULT_ANTHROPIC_MODEL,
    DEFAULT_FASTINO_MODEL,
    DEFAULT_GEMINI_MODEL,
    DEFAULT_JEV_MODEL,
    DEFAULT_LIQUID_MODEL,
    AnthropicClient,
    FastinoGlideClassifier,
    GeminiClient,
    JevClassifier,
    LiquidClassifier,
    LLMClassifier,
)
from optihome.benchmarks.models import ModelKind, ModelSpec
from optihome.ports import Classifier, DiagnosticClassifier


class BenchmarkClassifier(Classifier, DiagnosticClassifier, Protocol):
    """Protocol for adapters implementing both ``Classifier`` and ``DiagnosticClassifier``."""

DEFAULT_MODEL_SPECS: tuple[ModelSpec, ...] = (
    ModelSpec(
        label="fastino-glide",
        provider="fastino",
        model_id=DEFAULT_FASTINO_MODEL,
        model_kind=ModelKind.DECISION,
    ),
    ModelSpec(
        label="jev",
        provider="typesafe",
        model_id=DEFAULT_JEV_MODEL,
        model_kind=ModelKind.DECISION,
    ),
    ModelSpec(
        label="liquid-d1.3-ultra",
        provider="liquid",
        model_id=DEFAULT_LIQUID_MODEL,
        model_kind=ModelKind.DECISION,
    ),
    ModelSpec(
        label="claude-haiku",
        provider="anthropic",
        model_id=DEFAULT_ANTHROPIC_MODEL,
        model_kind=ModelKind.LLM,
    ),
    ModelSpec(
        label="gemini-hydrogen",
        provider="gemini",
        model_id=DEFAULT_GEMINI_MODEL,
        model_kind=ModelKind.LLM,
    ),
)


def resolve_model_specs(labels: Sequence[str] | None = None) -> tuple[ModelSpec, ...]:
    """Resolve a subset of ``DEFAULT_MODEL_SPECS`` by label, or return all defaults."""
    if not labels:
        return DEFAULT_MODEL_SPECS
    by_label = {spec.label: spec for spec in DEFAULT_MODEL_SPECS}
    resolved: list[ModelSpec] = []
    for raw_label in labels:
        label = raw_label.strip()
        if label not in by_label:
            valid = ", ".join(sorted(by_label))
            raise ValueError(f"Unknown model label {label!r}. Valid labels: {valid}")
        resolved.append(by_label[label])
    return tuple(resolved)


def build_classifier(spec: ModelSpec) -> BenchmarkClassifier:
    """Instantiate the concrete ``DiagnosticClassifier`` adapter for ``spec``."""
    if spec.provider == "typesafe":
        return JevClassifier(model=spec.model_id)
    if spec.provider == "liquid":
        return LiquidClassifier(model=spec.model_id)
    if spec.provider == "fastino":
        return FastinoGlideClassifier(model=spec.model_id)
    if spec.provider == "gemini":
        return LLMClassifier(backend=GeminiClient(model=spec.model_id), temperature=0.0)
    if spec.provider == "anthropic":
        return LLMClassifier(backend=AnthropicClient(model=spec.model_id), temperature=0.0)
    raise ValueError(f"Unsupported benchmark classifier provider: {spec.provider!r}")
