"""Deterministic frozen benchmark case generator built on top of ``optihome.scenarios``."""

from __future__ import annotations

import random
from collections.abc import Sequence
from pathlib import Path

from optihome.benchmarks.models import (
    BenchmarkCase,
    BenchmarkOperation,
    case_from_jsonl_line,
    case_to_jsonl_line,
)
from optihome.domain import (
    QuestionTopic,
    SearchCriteria,
    applicable_relaxation_actions,
)
from optihome.scenarios import (
    ScenarioArchetype,
    WorkplacePool,
    generate_scenarios,
)

_NARROWING_TOPICS: tuple[QuestionTopic, ...] = (
    QuestionTopic.BUDGET,
    QuestionTopic.DEAL,
    QuestionTopic.HOUSING_TYPE,
    QuestionTopic.FLOOR_SPACE,
    QuestionTopic.EXTRA_COMMUTE,
)


def _unanswered_narrowing_topics(criteria: SearchCriteria) -> tuple[QuestionTopic, ...]:
    """Return unanswered narrowing topics for a post-search ``too_many`` state."""
    missing: list[QuestionTopic] = []
    budget = criteria.budget
    if (
        budget.max_sale is None
        and budget.max_deposit is None
        and budget.max_monthly_rent is None
    ):
        missing.append(QuestionTopic.BUDGET)
    if criteria.deals is None:
        missing.append(QuestionTopic.DEAL)
    if criteria.housing_types is None:
        missing.append(QuestionTopic.HOUSING_TYPE)
    if criteria.min_floor_space is None:
        missing.append(QuestionTopic.FLOOR_SPACE)
    if len(criteria.commute_constraints) < 2:
        missing.append(QuestionTopic.EXTRA_COMMUTE)
    return tuple(missing)


def generate_benchmark_cases(
    *,
    cases_per_op: int = 50,
    seed: int = 42,
    workplace_pool: WorkplacePool | None = None,
) -> tuple[BenchmarkCase, ...]:
    """Generate deterministic frozen ``choose_next_topic`` and ``choose_relaxation`` cases."""
    if cases_per_op < 1:
        raise ValueError("cases_per_op must be at least 1.")

    rng = random.Random(seed)
    # Oversample slightly so filtering to >=2 options always fills cases_per_op cleanly.
    topic_scenarios = generate_scenarios(
        count=max(cases_per_op * 3, 20),
        seed=seed + 101,
        workplace_pool=workplace_pool,
        archetypes=(ScenarioArchetype.PARTIAL, ScenarioArchetype.BROAD),
        archetype_weights={
            ScenarioArchetype.PARTIAL: 0.70,
            ScenarioArchetype.BROAD: 0.30,
        },
        id_prefix="bench-topic",
    )
    relax_scenarios = generate_scenarios(
        count=max(cases_per_op * 3, 20),
        seed=seed + 202,
        workplace_pool=workplace_pool,
        archetypes=(
            ScenarioArchetype.TIGHT,
            ScenarioArchetype.STANDARD,
            ScenarioArchetype.DUAL_INCOME,
        ),
        archetype_weights={
            ScenarioArchetype.TIGHT: 0.50,
            ScenarioArchetype.STANDARD: 0.30,
            ScenarioArchetype.DUAL_INCOME: 0.20,
        },
        id_prefix="bench-relax",
    )

    topic_cases: list[BenchmarkCase] = []
    for scenario in topic_scenarios:
        if len(topic_cases) >= cases_per_op:
            break
        criteria = scenario.expected_criteria
        if not criteria.commute_constraints:
            continue
        unanswered = _unanswered_narrowing_topics(criteria)
        if len(unanswered) < 2:
            continue
        idx = len(topic_cases) + 1
        topic_cases.append(
            BenchmarkCase(
                case_id=f"topic-{idx:04d}",
                scenario_id=scenario.id,
                archetype=scenario.archetype.value,
                style=scenario.style.value,
                quirks=scenario.metadata.quirks,
                operation=BenchmarkOperation.CHOOSE_NEXT_TOPIC,
                criteria=criteria,
                candidate_count=rng.randint(35, 280),
                last_user_text=scenario.prompt,
                available_options=tuple(t.value for t in unanswered),
            )
        )

    relax_cases: list[BenchmarkCase] = []
    for scenario in relax_scenarios:
        if len(relax_cases) >= cases_per_op:
            break
        criteria = scenario.expected_criteria
        if not criteria.commute_constraints:
            continue
        actions = applicable_relaxation_actions(criteria)
        if len(actions) < 2:
            continue
        idx = len(relax_cases) + 1
        relax_cases.append(
            BenchmarkCase(
                case_id=f"relax-{idx:04d}",
                scenario_id=scenario.id,
                archetype=scenario.archetype.value,
                style=scenario.style.value,
                quirks=scenario.metadata.quirks,
                operation=BenchmarkOperation.CHOOSE_RELAXATION,
                criteria=criteria,
                candidate_count=rng.choice((0, 0, 1, 2)),
                last_user_text=scenario.prompt,
                available_options=tuple(a.value for a in actions),
            )
        )

    return tuple(topic_cases + relax_cases)


def save_cases_jsonl(cases: Sequence[BenchmarkCase], path: str | Path) -> Path:
    """Write frozen benchmark cases to a JSONL file."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8") as fh:
        for case in cases:
            fh.write(case_to_jsonl_line(case) + "\n")
    return target


def load_cases_jsonl(path: str | Path) -> tuple[BenchmarkCase, ...]:
    """Load frozen benchmark cases from a JSONL file."""
    target = Path(path)
    cases: list[BenchmarkCase] = []
    with target.open("r", encoding="utf-8") as fh:
        for line in fh:
            stripped = line.strip()
            if stripped:
                cases.append(case_from_jsonl_line(stripped))
    return tuple(cases)
