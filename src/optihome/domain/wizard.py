"""Pure wizard domain types and constraint-merging rules."""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum
from typing import TypeVar

from optihome.domain.models import (
    Budget,
    CommuteConstraint,
    Deal,
    HousingType,
    Priority,
    SearchCriteria,
    SortCriterion,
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
    replace_commute_targets: tuple[str, ...] = ()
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
    sort_criterion: SortCriterion | None = None
    clear_sort_criterion: bool = False
    include_short_term: bool | None = None
    include_partial_unit: bool | None = None


def _normalize_key(text: str) -> str:
    return " ".join(text.split()).casefold()


def _disambiguate_label(label: str, used_norm_labels: set[str]) -> str:
    base = label.strip()
    if _normalize_key(base) not in used_norm_labels:
        return base
    suffix = 2
    while True:
        candidate = f"{base} ({suffix})"
        if _normalize_key(candidate) not in used_norm_labels:
            return candidate
        suffix += 1


def _resolve_updated_label(
    incoming_label: str,
    previous_label: str,
    other_norm_labels: set[str],
) -> str:
    cleaned = incoming_label.strip()
    if _normalize_key(cleaned) not in other_norm_labels:
        return cleaned
    if _normalize_key(previous_label) not in other_norm_labels:
        return previous_label
    return _disambiguate_label(cleaned, other_norm_labels)


def _consume_matching_targets(
    remaining_targets: list[str],
    constraint: CommuteConstraint,
) -> None:
    keys = {_normalize_key(constraint.label), _normalize_key(constraint.destination_query)}
    remaining_targets[:] = [t for t in remaining_targets if t not in keys]


def _find_replace_target_index(
    merged: list[CommuteConstraint],
    remaining_targets: list[str],
    incoming_label: str,
) -> tuple[int, str] | None:
    if not remaining_targets:
        return None
    norm_incoming_label = _normalize_key(incoming_label)
    prioritized = (
        [norm_incoming_label, *[t for t in remaining_targets if t != norm_incoming_label]]
        if norm_incoming_label in remaining_targets
        else remaining_targets
    )
    for target in prioritized:
        for idx, prev in enumerate(merged):
            if (
                _normalize_key(prev.label) == target
                or _normalize_key(prev.destination_query) == target
            ):
                return idx, target
    return None


def _merge_commute_constraints(
    existing: tuple[CommuteConstraint, ...],
    incoming: tuple[CommuteConstraint, ...],
    replace_targets: tuple[str, ...] = (),
) -> tuple[CommuteConstraint, ...]:
    merged = list(existing)
    remaining_targets = [_normalize_key(t) for t in replace_targets if t.strip()]

    for item in incoming:
        norm_query = _normalize_key(item.destination_query)

        # 1. Update in place when the destination address matches an existing constraint.
        query_match_idx = next(
            (
                idx
                for idx, prev in enumerate(merged)
                if _normalize_key(prev.destination_query) == norm_query
            ),
            None,
        )
        if query_match_idx is not None:
            prev = merged[query_match_idx]
            other_labels = {
                _normalize_key(c.label) for i, c in enumerate(merged) if i != query_match_idx
            }
            final_label = _resolve_updated_label(item.label, prev.label, other_labels)
            merged[query_match_idx] = replace(item, label=final_label)
            _consume_matching_targets(remaining_targets, prev)
            continue

        # 2. Replace in place when the update explicitly targets an existing constraint.
        target_match = _find_replace_target_index(merged, remaining_targets, item.label)
        if target_match is not None:
            replace_idx, matched_target = target_match
            remaining_targets.remove(matched_target)
            other_labels = {
                _normalize_key(c.label) for i, c in enumerate(merged) if i != replace_idx
            }
            final_label = _disambiguate_label(item.label, other_labels)
            merged[replace_idx] = replace(item, label=final_label)
            continue

        # 3. Distinct new destination: preserve all existing ones and disambiguate colliding labels.
        used_labels = {_normalize_key(c.label) for c in merged}
        final_label = _disambiguate_label(item.label, used_labels)
        merged.append(replace(item, label=final_label))

    return tuple(merged)


def merge_criteria(current: SearchCriteria, update: ConstraintUpdate) -> SearchCriteria:
    """Apply a ``ConstraintUpdate`` onto ``current`` ``SearchCriteria``."""
    commutes = (
        _merge_commute_constraints(
            current.commute_constraints,
            update.commute_constraints,
            update.replace_commute_targets,
        )
        if update.commute_constraints
        else current.commute_constraints
    )

    next_sort = (
        SortCriterion.default()
        if update.clear_sort_criterion
        else (update.sort_criterion if update.sort_criterion is not None else current.sort_criterion)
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
        sort_criterion=next_sort,
        include_short_term=(
            update.include_short_term
            if update.include_short_term is not None
            else current.include_short_term
        ),
        include_partial_unit=(
            update.include_partial_unit
            if update.include_partial_unit is not None
            else current.include_partial_unit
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
