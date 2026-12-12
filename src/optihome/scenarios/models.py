"""Data models and canonical JSONL codec for procedurally generated scenarios."""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from optihome.domain import (
    SearchCriteria,
    deserialize_search_criteria,
    serialize_domain,
)

SCENARIO_SCHEMA_VERSION: int = 1


class WorkplaceSource(StrEnum):
    """Where a workplace destination originated."""

    JUSO = "juso"
    LANDMARK = "landmark"


class ScenarioArchetype(StrEnum):
    """High-level scenario category for stratified evaluation and stress testing."""

    STANDARD = "standard"
    PARTIAL = "partial"
    TIGHT = "tight"
    BROAD = "broad"
    DUAL_INCOME = "dual_income"


class PromptStyle(StrEnum):
    """Conversational register of the rendered Korean prompt."""

    FORMAL = "formal"
    CASUAL = "casual"
    TERSE = "terse"
    MESSY = "messy"


@dataclass(frozen=True, slots=True)
class Workplace:
    """A Seoul workplace destination usable in a generated prompt."""

    query: str
    road_address: str
    gu: str
    dong: str
    building_name: str
    building_type: str
    source: WorkplaceSource

    @property
    def destination_tokens(self) -> tuple[str, ...]:
        """Return normalized tokens helpful for fuzzy destination matching."""
        raw_parts = (self.query, self.road_address, self.gu, self.dong, self.building_name)
        seen: set[str] = set()
        tokens: list[str] = []
        for part in raw_parts:
            cleaned = part.strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                tokens.append(cleaned)
        return tuple(tokens)


@dataclass(frozen=True, slots=True)
class ScoringHints:
    """Hints enabling fuzzy evaluation in a downstream benchmark harness."""

    floor_space_unit: str | None = None
    destination_tokens: tuple[tuple[str, ...], ...] = ()
    expected_outcome_hint: str | None = None


@dataclass(frozen=True, slots=True)
class ScenarioMetadata:
    """Provenance and slicing tags for failure analysis in a benchmark harness."""

    workplace_sources: tuple[WorkplaceSource, ...] = ()
    omitted_fields: tuple[str, ...] = ()
    quirks: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Scenario:
    """A single procedurally generated Korean prompt paired with ground-truth criteria."""

    id: str
    seed: int
    archetype: ScenarioArchetype
    style: PromptStyle
    prompt: str
    expected_criteria: SearchCriteria
    scoring_hints: ScoringHints
    metadata: ScenarioMetadata
    schema_version: int = SCENARIO_SCHEMA_VERSION


def scenario_to_dict(scenario: Scenario) -> dict[str, Any]:
    """Serialize a ``Scenario`` into a canonical JSON-safe dictionary."""
    return {
        "schema_version": scenario.schema_version,
        "id": scenario.id,
        "seed": scenario.seed,
        "archetype": scenario.archetype.value,
        "style": scenario.style.value,
        "prompt": scenario.prompt,
        "expected_criteria": serialize_domain(scenario.expected_criteria),
        "scoring_hints": {
            "floor_space_unit": scenario.scoring_hints.floor_space_unit,
            "destination_tokens": [list(t) for t in scenario.scoring_hints.destination_tokens],
            "expected_outcome_hint": scenario.scoring_hints.expected_outcome_hint,
        },
        "metadata": {
            "workplace_sources": [s.value for s in scenario.metadata.workplace_sources],
            "omitted_fields": list(scenario.metadata.omitted_fields),
            "quirks": list(scenario.metadata.quirks),
        },
    }


def scenario_from_dict(data: dict[str, Any]) -> Scenario:
    """Deserialize a ``Scenario`` from a dictionary produced by ``scenario_to_dict``."""
    hints_data = data.get("scoring_hints") or {}
    meta_data = data.get("metadata") or {}
    return Scenario(
        schema_version=int(data.get("schema_version", SCENARIO_SCHEMA_VERSION)),
        id=str(data["id"]),
        seed=int(data["seed"]),
        archetype=ScenarioArchetype(data["archetype"]),
        style=PromptStyle(data["style"]),
        prompt=str(data["prompt"]),
        expected_criteria=deserialize_search_criteria(data["expected_criteria"]),
        scoring_hints=ScoringHints(
            floor_space_unit=hints_data.get("floor_space_unit"),
            destination_tokens=tuple(
                tuple(str(tok) for tok in group)
                for group in hints_data.get("destination_tokens", [])
            ),
            expected_outcome_hint=hints_data.get("expected_outcome_hint"),
        ),
        metadata=ScenarioMetadata(
            workplace_sources=tuple(
                WorkplaceSource(s) for s in meta_data.get("workplace_sources", [])
            ),
            omitted_fields=tuple(str(f) for f in meta_data.get("omitted_fields", [])),
            quirks=tuple(str(q) for q in meta_data.get("quirks", [])),
        ),
    )


def scenario_to_jsonl_line(scenario: Scenario) -> str:
    """Serialize a ``Scenario`` to a single-line UTF-8 JSON string."""
    return json.dumps(scenario_to_dict(scenario), ensure_ascii=False, separators=(",", ":"))


def scenario_from_jsonl_line(line: str) -> Scenario:
    """Deserialize a ``Scenario`` from a single JSONL line."""
    return scenario_from_dict(json.loads(line))
