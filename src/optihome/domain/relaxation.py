"""Pure domain types and rules for constraint relaxation matching ``Spec.Relaxation``."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import assert_never

from optihome.domain.diagnostics import ClassifierCallDiagnostics
from optihome.domain.formatting import format_manwon
from optihome.domain.models import (
    Budget,
    CommuteConstraint,
    Deal,
    HousingType,
    Priority,
    SearchCriteria,
    SearchResult,
)
from optihome.domain.wizard import ConstraintUpdate

COMMUTE_EXPAND_STEP_MINUTES: int = 15
MAX_COMMUTE_MINUTES: int = 180
BUDGET_INCREASE_FACTOR: float = 1.2
FLOOR_SPACE_LOWER_FACTOR: float = 0.8
MIN_FLOOR_SPACE_CLEAR_THRESHOLD: float = 15.0


class RelaxationAction(StrEnum):
    """A kind of constraint loosening used when a search yields too few candidates."""

    EXPAND_COMMUTE = "expand_commute"
    INCREASE_BUDGET = "increase_budget"
    BROADEN_HOUSING_TYPES = "broaden_housing_types"
    BROADEN_DEALS = "broaden_deals"
    LOWER_MIN_FLOOR_SPACE = "lower_min_floor_space"


class RelaxationMode(StrEnum):
    """How a constraint relaxation is applied during a conversation."""

    PROPOSE = "propose"
    AUTO_APPLY = "auto_apply"


class RelaxationStatus(StrEnum):
    """Lifecycle status of background constraint relaxation for the current turn."""

    IDLE = "idle"
    RUNNING = "running"
    READY = "ready"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class RelaxationDecision:
    """Jev's dynamic choice of which constraint to loosen and how to apply it."""

    action: RelaxationAction
    mode: RelaxationMode


@dataclass(frozen=True, slots=True)
class RelaxationAttempt:
    """Completed background relaxation result with before/after criteria and candidate delta."""

    original_criteria: SearchCriteria
    relaxed_criteria: SearchCriteria
    actions_applied: tuple[RelaxationAction, ...]
    descriptions: tuple[str, ...]
    mode: RelaxationMode
    result: SearchResult
    original_count: int
    additional_candidates: int
    run_id: str | None = None
    step_number: int | None = None
    classifier_calls: tuple[ClassifierCallDiagnostics, ...] = ()
    duration_ms: float | None = None


@dataclass(frozen=True, slots=True)
class RelaxationFeedback:
    """Structured interpretation of a user's open-ended reply during sparse-result relaxation."""

    accept_relaxed: bool = False
    revert_actions: tuple[RelaxationAction, ...] = ()
    lock_actions: tuple[RelaxationAction, ...] = ()
    willing_actions: tuple[RelaxationAction, ...] = ()
    constraint_update: ConstraintUpdate = field(default_factory=ConstraintUpdate)


_ALL_DEALS: tuple[Deal, ...] = (Deal.SALE, Deal.JEONSE, Deal.WOLSE)
_DEAL_LABELS: dict[Deal, str] = {
    Deal.SALE: "매매",
    Deal.JEONSE: "전세",
    Deal.WOLSE: "월세",
}


def _budget_caps_deal(budget: Budget, deal: Deal) -> bool:
    """Return ``True`` when ``budget`` imposes an explicit cap on ``deal``."""
    match deal:
        case Deal.SALE:
            return budget.max_sale is not None
        case Deal.JEONSE:
            return budget.max_deposit is not None
        case Deal.WOLSE:
            return budget.max_deposit is not None and budget.max_monthly_rent is not None
        case _ as unreachable:
            assert_never(unreachable)


def _budget_has_any_cap(budget: Budget) -> bool:
    return (
        budget.max_sale is not None
        or budget.max_deposit is not None
        or budget.max_monthly_rent is not None
    )


def _broadened_deals(
    current_deals: tuple[Deal, ...] | None,
    budget: Budget,
) -> tuple[Deal, ...] | None:
    """Return the budget-safe deal set after applying ``BROADEN_DEALS``.

    Matches ``Spec.Relaxation.broadenedDeals``: when any budget cap is active,
    only deal types explicitly capped by ``budget`` may be added beyond
    ``current_deals``, preventing e.g. a rental search with ``max_sale=None``
    from opening uncapped ``sale`` listings.
    """
    if current_deals is None:
        return None
    if not _budget_has_any_cap(budget):
        return None
    current_set = set(current_deals)
    target = tuple(d for d in _ALL_DEALS if d in current_set or _budget_caps_deal(budget, d))
    if len(target) == len(_ALL_DEALS):
        return None
    return target


def _can_broaden_deals(criteria: SearchCriteria) -> bool:
    if criteria.deals is None:
        return False
    current_set = set(criteria.deals)
    has_cap = _budget_has_any_cap(criteria.budget)
    return any(
        d not in current_set and (not has_cap or _budget_caps_deal(criteria.budget, d))
        for d in _ALL_DEALS
    )


def _active_budget_fields(criteria: SearchCriteria) -> tuple[bool, bool, bool]:
    """Return ``(sale_active, deposit_active, monthly_rent_active)`` for ``criteria.deals``."""
    if criteria.deals is None:
        return True, True, True
    deals = set(criteria.deals)
    return (
        Deal.SALE in deals,
        Deal.JEONSE in deals or Deal.WOLSE in deals,
        Deal.WOLSE in deals,
    )


def _has_budget_cap(criteria: SearchCriteria) -> bool:
    sale_active, deposit_active, rent_active = _active_budget_fields(criteria)
    return (
        (sale_active and criteria.budget.max_sale is not None)
        or (deposit_active and criteria.budget.max_deposit is not None)
        or (rent_active and criteria.budget.max_monthly_rent is not None)
    )


def _can_expand_commute(criteria: SearchCriteria) -> bool:
    return any(
        c.priority is Priority.REQUIRED and c.max_travel_minutes < MAX_COMMUTE_MINUTES
        for c in criteria.commute_constraints
    )


def applicable_relaxation_actions(
    criteria: SearchCriteria,
    locked_actions: frozenset[RelaxationAction] = frozenset(),
    *,
    empty_required_intersection: bool = False,
) -> tuple[RelaxationAction, ...]:
    """Return the unlocked ``RelaxationAction``s that can meaningfully loosen ``criteria``."""
    if empty_required_intersection:
        if (
            RelaxationAction.EXPAND_COMMUTE not in locked_actions
            and _can_expand_commute(criteria)
        ):
            return (RelaxationAction.EXPAND_COMMUTE,)
        return ()

    actions: list[RelaxationAction] = []
    if RelaxationAction.EXPAND_COMMUTE not in locked_actions and _can_expand_commute(criteria):
        actions.append(RelaxationAction.EXPAND_COMMUTE)
    if RelaxationAction.INCREASE_BUDGET not in locked_actions and _has_budget_cap(criteria):
        actions.append(RelaxationAction.INCREASE_BUDGET)
    if (
        RelaxationAction.BROADEN_HOUSING_TYPES not in locked_actions
        and criteria.housing_types is not None
        and len(set(criteria.housing_types)) < len(HousingType)
    ):
        actions.append(RelaxationAction.BROADEN_HOUSING_TYPES)
    if (
        RelaxationAction.BROADEN_DEALS not in locked_actions
        and _can_broaden_deals(criteria)
    ):
        actions.append(RelaxationAction.BROADEN_DEALS)
    if (
        RelaxationAction.LOWER_MIN_FLOOR_SPACE not in locked_actions
        and criteria.min_floor_space is not None
        and criteria.min_floor_space > 0
    ):
        actions.append(RelaxationAction.LOWER_MIN_FLOOR_SPACE)
    return tuple(actions)


def _bump_cap(value: int | None, *, step: int) -> int | None:
    if value is None:
        return None
    increased = round(value * BUDGET_INCREASE_FACTOR / step) * step
    return max(value + step, increased)


def apply_relaxation_action(
    criteria: SearchCriteria,
    action: RelaxationAction,
) -> tuple[SearchCriteria, str]:
    """Apply a single ``RelaxationAction`` to ``criteria`` and return ``(updated, description)``."""
    match action:
        case RelaxationAction.EXPAND_COMMUTE:
            updated_commutes: list[CommuteConstraint] = []
            changes: list[str] = []
            for c in criteria.commute_constraints:
                if c.priority is Priority.REQUIRED:
                    new_minutes = min(
                        MAX_COMMUTE_MINUTES,
                        c.max_travel_minutes + COMMUTE_EXPAND_STEP_MINUTES,
                    )
                    if new_minutes != c.max_travel_minutes:
                        changes.append(f"{c.label}: {c.max_travel_minutes}분 → {new_minutes}분")
                    updated_commutes.append(replace(c, max_travel_minutes=new_minutes))
                else:
                    updated_commutes.append(c)
            desc = (
                f"필수 통근 시간 확대 ({', '.join(changes)})"
                if changes
                else "필수 통근 시간 확대"
            )
            return replace(criteria, commute_constraints=tuple(updated_commutes)), desc

        case RelaxationAction.INCREASE_BUDGET:
            sale_active, deposit_active, rent_active = _active_budget_fields(criteria)
            new_budget = Budget(
                max_sale=_bump_cap(criteria.budget.max_sale, step=100)
                if sale_active
                else criteria.budget.max_sale,
                max_deposit=_bump_cap(criteria.budget.max_deposit, step=100)
                if deposit_active
                else criteria.budget.max_deposit,
                max_monthly_rent=_bump_cap(criteria.budget.max_monthly_rent, step=10)
                if rent_active
                else criteria.budget.max_monthly_rent,
            )
            parts: list[str] = []
            if sale_active and new_budget.max_sale is not None:
                parts.append(f"매매 ≤ {format_manwon(new_budget.max_sale)}")
            if deposit_active and new_budget.max_deposit is not None:
                parts.append(f"보증금 ≤ {format_manwon(new_budget.max_deposit)}")
            if rent_active and new_budget.max_monthly_rent is not None:
                parts.append(f"월세 ≤ {format_manwon(new_budget.max_monthly_rent)}")
            detail = f" ({', '.join(parts)})" if parts else ""
            return replace(criteria, budget=new_budget), f"예산 상한 약 20% 상향{detail}"

        case RelaxationAction.BROADEN_HOUSING_TYPES:
            return (
                replace(criteria, housing_types=None),
                "아파트·연립·다세대·오피스텔 전체 포함으로 주택 유형 확대",
            )

        case RelaxationAction.BROADEN_DEALS:
            target_deals = _broadened_deals(criteria.deals, criteria.budget)
            if target_deals is None:
                desc = "매매·전세·월세 전체 포함으로 거래 유형 확대"
            else:
                labels = "·".join(_DEAL_LABELS[d] for d in target_deals)
                desc = f"{labels} 포함으로 거래 유형 확대"
            return (
                replace(criteria, deals=target_deals),
                desc,
            )

        case RelaxationAction.LOWER_MIN_FLOOR_SPACE:
            current_floor = criteria.min_floor_space
            if current_floor is None:
                return criteria, "최소 전용면적 제한 해제"
            if current_floor <= MIN_FLOOR_SPACE_CLEAR_THRESHOLD:
                return (
                    replace(criteria, min_floor_space=None),
                    f"최소 전용면적 제한 해제 (기존 {current_floor:.1f}m²)",
                )
            new_floor = round(current_floor * FLOOR_SPACE_LOWER_FACTOR, 1)
            return (
                replace(criteria, min_floor_space=new_floor),
                f"최소 전용면적 하향 ({current_floor:.1f}m² → {new_floor:.1f}m²)",
            )

        case _ as unreachable:
            assert_never(unreachable)


def revert_relaxation_actions(
    *,
    original: SearchCriteria,
    relaxed: SearchCriteria,
    actions_to_revert: Iterable[RelaxationAction],
) -> SearchCriteria:
    """Restore only the dimensions in ``actions_to_revert`` from ``original`` onto ``relaxed``."""
    reverted = set(actions_to_revert)
    return SearchCriteria(
        commute_constraints=(
            original.commute_constraints
            if RelaxationAction.EXPAND_COMMUTE in reverted
            else relaxed.commute_constraints
        ),
        budget=(
            original.budget
            if RelaxationAction.INCREASE_BUDGET in reverted
            else relaxed.budget
        ),
        housing_types=(
            original.housing_types
            if RelaxationAction.BROADEN_HOUSING_TYPES in reverted
            else relaxed.housing_types
        ),
        deals=(
            original.deals
            if RelaxationAction.BROADEN_DEALS in reverted
            else relaxed.deals
        ),
        min_floor_space=(
            original.min_floor_space
            if RelaxationAction.LOWER_MIN_FLOOR_SPACE in reverted
            else relaxed.min_floor_space
        ),
        sort_criterion=relaxed.sort_criterion,
        include_short_term=relaxed.include_short_term,
        include_partial_unit=relaxed.include_partial_unit,
    )
