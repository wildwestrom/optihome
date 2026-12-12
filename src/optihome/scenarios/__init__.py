"""Procedural Seoul housing-search scenario generator for OptiHome."""

from __future__ import annotations

from optihome.scenarios.models import (
    SCENARIO_SCHEMA_VERSION,
    PromptStyle,
    Scenario,
    ScenarioArchetype,
    ScenarioMetadata,
    ScoringHints,
    Workplace,
    WorkplaceSource,
    scenario_from_dict,
    scenario_from_jsonl_line,
    scenario_to_dict,
    scenario_to_jsonl_line,
)
from optihome.scenarios.sampler import (
    DEFAULT_ARCHETYPE_WEIGHTS,
    PYEONG_TO_M2,
    generate_scenario,
    generate_scenarios,
)
from optihome.scenarios.workplaces import (
    DEFAULT_JUSO_SEOUL_PATH,
    DEFAULT_WORKPLACE_BUILDING_TYPES,
    DEFAULT_WORKPLACE_CACHE_PATH,
    SEOUL_JOB_HUB_GUS,
    SEOUL_LANDMARKS,
    WorkplacePool,
    build_workplace_index,
    load_or_build_workplace_index,
)

__all__ = [
    "DEFAULT_ARCHETYPE_WEIGHTS",
    "DEFAULT_JUSO_SEOUL_PATH",
    "DEFAULT_WORKPLACE_BUILDING_TYPES",
    "DEFAULT_WORKPLACE_CACHE_PATH",
    "PYEONG_TO_M2",
    "SCENARIO_SCHEMA_VERSION",
    "SEOUL_JOB_HUB_GUS",
    "SEOUL_LANDMARKS",
    "PromptStyle",
    "Scenario",
    "ScenarioArchetype",
    "ScenarioMetadata",
    "ScoringHints",
    "Workplace",
    "WorkplacePool",
    "WorkplaceSource",
    "build_workplace_index",
    "generate_scenario",
    "generate_scenarios",
    "load_or_build_workplace_index",
    "scenario_from_dict",
    "scenario_from_jsonl_line",
    "scenario_to_dict",
    "scenario_to_jsonl_line",
]
