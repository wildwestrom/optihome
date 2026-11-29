"""Pure wizard domain types and constraint-merging rules."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TypeVar

from optihome.domain.models import (
    Budget,
    CommuteConstraint,
    Deal,
    HousingType,
    Priority,
    SearchCriteria,
)

_T = TypeVar("_T")


def _apply_field(current: _T | None, incoming: _T | None, clear: bool) -> _T | None:
    if clear:
        return None
    return incoming if incoming is not None else current


class QuestionTopic(StrEnum):
    """Structured question topics tracked by the adaptive guided wizard."""

    COMMUTE = "commute"
    BUDGET = "budget"
    DEAL = "deal"
    HOUSING_TYPE = "housing_type"
    FLOOR_SPACE = "floor_space"
    EXTRA_COMMUTE = "extra_commute"


NARROWING_TOPICS: tuple[QuestionTopic, ...] = (
    QuestionTopic.BUDGET,
    QuestionTopic.DEAL,
    QuestionTopic.HOUSING_TYPE,
    QuestionTopic.FLOOR_SPACE,
    QuestionTopic.EXTRA_COMMUTE,
)


@dataclass(frozen=True, slots=True)
class ConstraintUpdate:
    """Structured constraint updates extracted from a single free-text user reply."""

    commute_constraints: tuple[CommuteConstraint, ...] = ()
    budget_max_sale: int | None = None
    budget_max_deposit: int | None = None
    budget_max_monthly_rent: int | None = None
    housing_types: tuple[HousingType, ...] | None = None
    deals: tuple[Deal, ...] | None = None
    min_floor_space: float | None = None
    clear_budget_sale: bool = False
    clear_budget_deposit: bool = False
    clear_budget_monthly_rent: bool = False
    clear_housing_types: bool = False
    clear_deals: bool = False
    clear_min_floor_space: bool = False


def _merge_commute_constraints(
    existing: tuple[CommuteConstraint, ...],
    incoming: tuple[CommuteConstraint, ...],
) -> tuple[CommuteConstraint, ...]:
    merged = list(existing)
    for item in incoming:
        norm_label = item.label.strip().casefold()
        norm_query = item.destination_query.strip().casefold()
        replaced = False
        for idx, prev in enumerate(merged):
            if (
                prev.label.strip().casefold() == norm_label
                or prev.destination_query.strip().casefold() == norm_query
            ):
                merged[idx] = item
                replaced = True
                break
        if not replaced:
            merged.append(item)
    return tuple(merged)


def merge_criteria(current: SearchCriteria, update: ConstraintUpdate) -> SearchCriteria:
    """Apply a ``ConstraintUpdate`` onto ``current`` ``SearchCriteria``."""
    commutes = (
        _merge_commute_constraints(current.commute_constraints, update.commute_constraints)
        if update.commute_constraints
        else current.commute_constraints
    )

    return SearchCriteria(
        commute_constraints=commutes,
        budget=Budget(
            max_sale=_apply_field(
                current.budget.max_sale, update.budget_max_sale, update.clear_budget_sale
            ),
            max_deposit=_apply_field(
                current.budget.max_deposit, update.budget_max_deposit, update.clear_budget_deposit
            ),
            max_monthly_rent=_apply_field(
                current.budget.max_monthly_rent,
                update.budget_max_monthly_rent,
                update.clear_budget_monthly_rent,
            ),
        ),
        housing_types=_apply_field(
            current.housing_types, update.housing_types, update.clear_housing_types
        ),
        deals=_apply_field(current.deals, update.deals, update.clear_deals),
        min_floor_space=_apply_field(
            current.min_floor_space, update.min_floor_space, update.clear_min_floor_space
        ),
    )


def topics_populated_by(
    update: ConstraintUpdate,
    merged: SearchCriteria,
) -> frozenset[QuestionTopic]:
    """Return the set of ``QuestionTopic``s populated or explicitly cleared by ``update``."""
    populated: set[QuestionTopic] = set()

    if update.commute_constraints:
        if merged.has_required_commute:
            populated.add(QuestionTopic.COMMUTE)
        if len(merged.commute_constraints) >= 2 or any(
            c.priority is Priority.PREFERRED for c in update.commute_constraints
        ):
            populated.add(QuestionTopic.EXTRA_COMMUTE)

    if (
        update.budget_max_sale is not None
        or update.budget_max_deposit is not None
        or update.budget_max_monthly_rent is not None
        or update.clear_budget_sale
        or update.clear_budget_deposit
        or update.clear_budget_monthly_rent
    ):
        populated.add(QuestionTopic.BUDGET)

    if update.deals is not None or update.clear_deals:
        populated.add(QuestionTopic.DEAL)

    if update.housing_types is not None or update.clear_housing_types:
        populated.add(QuestionTopic.HOUSING_TYPE)

    if update.min_floor_space is not None or update.clear_min_floor_space:
        populated.add(QuestionTopic.FLOOR_SPACE)

    return frozenset(populated)
