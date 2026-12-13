"""Pure candidate sorting rules mirroring ``Spec.Sorting`` in ``spec/Spec/Sorting.lean``."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence

from optihome.domain.models import (
    Candidate,
    CommuteConstraint,
    Deal,
    Priority,
    SortCriterion,
    SortKind,
)

SatisfiesFn = Callable[[int, CommuteConstraint], bool]
TravelMinutesFn = Callable[[int, CommuteConstraint], int | None]

_DEAL_PRICE_ORDER: dict[Deal, int] = {
    Deal.WOLSE: 0,
    Deal.JEONSE: 1,
    Deal.SALE: 2,
}


def _default_active_constraints(
    constraints: Sequence[CommuteConstraint],
) -> tuple[CommuteConstraint, ...]:
    required = tuple(c for c in constraints if c.priority is Priority.REQUIRED)
    if required:
        return required
    return tuple(c for c in constraints if c.priority is Priority.PREFERRED)


def active_commute_constraints(
    constraints: Sequence[CommuteConstraint],
    destination_label: str | None = None,
) -> tuple[CommuteConstraint, ...]:
    """Return the commute constraints active for ``shortestCommute`` ranking.

    Mirrors ``Spec.Sorting.activeCommuteConstraints``:
    - When ``destination_label`` is ``None``: uses all ``REQUIRED`` constraints if non-empty,
      otherwise all ``PREFERRED`` constraints.
    - When ``destination_label`` is provided: filters constraints matching ``c.label == label``
      (matching either ``REQUIRED`` or ``PREFERRED``), falling back to the default active set
      if no constraint has that label.
    """
    if destination_label is None:
        return _default_active_constraints(constraints)
    targeted = tuple(c for c in constraints if c.label == destination_label)
    if targeted:
        return targeted
    return _default_active_constraints(constraints)


def commute_key(
    travel_minutes: TravelMinutesFn,
    constraints: Sequence[CommuteConstraint],
    destination_label: str | None,
    location_id: int,
) -> tuple[int, int] | None:
    """Compute the minimax-then-sum commute ranking key ``(max_minutes, sum_minutes)``.

    Mirrors ``Spec.Sorting.commuteKey``: returns ``None`` when no active commute constraints
    apply or when any active constraint's travel duration is missing (``None``).
    """
    active = active_commute_constraints(constraints, destination_label)
    if not active:
        return None

    max_minutes: int | None = None
    total_minutes = 0
    for constraint in active:
        minutes = travel_minutes(location_id, constraint)
        if minutes is None:
            return None
        max_minutes = minutes if max_minutes is None else max(max_minutes, minutes)
        total_minutes += minutes

    assert max_minutes is not None
    return (max_minutes, total_minutes)


def _preferred_match_count(
    candidate: Candidate,
    constraints: Sequence[CommuteConstraint],
    satisfies: SatisfiesFn | None,
) -> int:
    if satisfies is not None:
        return sum(
            1
            for c in constraints
            if c.priority is Priority.PREFERRED and satisfies(candidate.location_id, c)
        )
    if constraints:
        matched = frozenset(candidate.matched_preferred)
        return sum(
            1
            for c in constraints
            if c.priority is Priority.PREFERRED and c.label in matched
        )
    return len(candidate.matched_preferred)


def _default_key(
    candidate: Candidate,
    constraints: Sequence[CommuteConstraint],
    satisfies: SatisfiesFn | None,
) -> tuple[int, int]:
    return (
        -_preferred_match_count(candidate, constraints, satisfies),
        -candidate.transaction_count,
    )


def _price_tuple(candidate: Candidate) -> tuple[int, int, int]:
    deal_rank = _DEAL_PRICE_ORDER[candidate.deal]
    if candidate.deal is Deal.WOLSE:
        return (deal_rank, candidate.latest_monthly_rent_manwon, candidate.latest_amount_manwon)
    return (deal_rank, candidate.latest_amount_manwon, 0)


def _floor_space_key(candidate: Candidate) -> tuple[int, float]:
    area = candidate.latest_floor_space
    if area is None or math.isnan(area):
        return (1, 0.0)
    return (0, -area)


def _commute_sort_key(
    candidate: Candidate,
    *,
    constraints: Sequence[CommuteConstraint],
    destination_label: str | None,
    travel_minutes: TravelMinutesFn | None,
) -> tuple[int, int, int]:
    lookup: TravelMinutesFn = (
        travel_minutes
        if travel_minutes is not None
        else lambda _loc_id, c: candidate.commute_minutes_for(c.label)
    )
    key = commute_key(lookup, constraints, destination_label, candidate.location_id)
    if key is None:
        return (1, 0, 0)
    return (0, key[0], key[1])


def sort_candidates(
    criterion: SortCriterion,
    candidates: Sequence[Candidate],
    *,
    constraints: Sequence[CommuteConstraint] = (),
    satisfies: SatisfiesFn | None = None,
    travel_minutes: TravelMinutesFn | None = None,
) -> list[Candidate]:
    """Stably sort candidates according to ``criterion``, mirroring ``Spec.Sorting.sortCandidates``.

    All non-default criteria break ties using default ordering (matched preferred count descending,
    then ``transaction_count`` descending), and Python's stable sort preserves input order on exact
    ties while always returning a permutation of ``candidates``.
    """
    items = list(candidates)
    if len(items) <= 1:
        return items

    if criterion.kind is SortKind.DEFAULT:
        items.sort(key=lambda c: _default_key(c, constraints, satisfies))
        return items

    if criterion.kind is SortKind.SHORTEST_COMMUTE:
        items.sort(
            key=lambda c: (
                _commute_sort_key(
                    c,
                    constraints=constraints,
                    destination_label=criterion.destination_label,
                    travel_minutes=travel_minutes,
                ),
                _default_key(c, constraints, satisfies),
            )
        )
        return items

    if criterion.kind is SortKind.LOWEST_PRICE:
        items.sort(key=lambda c: (_price_tuple(c), _default_key(c, constraints, satisfies)))
        return items

    # SortKind.LARGEST_FLOOR_SPACE
    items.sort(key=lambda c: (_floor_space_key(c), _default_key(c, constraints, satisfies)))
    return items


__all__ = [
    "SatisfiesFn",
    "SortCriterion",
    "SortKind",
    "TravelMinutesFn",
    "active_commute_constraints",
    "commute_key",
    "sort_candidates",
]
