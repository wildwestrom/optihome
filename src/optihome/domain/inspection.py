"""Pure domain projection for user-driven Candidate inspection cards."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from optihome.domain.models import (
    Budget,
    Candidate,
    Deal,
    HousingType,
    Precision,
    Priority,
    SearchCriteria,
    TransportMode,
)
from optihome.domain.wizard import QuestionTopic

CandidateKey = tuple[int, HousingType, Deal]


class CandidateSelectionSource(StrEnum):
    """UI surface from which a user selected a ``Candidate`` for inspection."""

    RANKED_LIST = "ranked_list"
    MAP_PIN = "map_pin"

_HOUSING_DISPLAY: dict[HousingType, str] = {
    HousingType.APARTMENT: "Apartment (아파트)",
    HousingType.VILLA: "Villa (연립다세대)",
    HousingType.DETACHED: "Detached (단독다가구)",
    HousingType.OFFICETEL: "Officetel (오피스텔)",
}

_DEAL_DISPLAY: dict[Deal, str] = {
    Deal.SALE: "Sale (매매)",
    Deal.JEONSE: "Jeonse (전세)",
    Deal.WOLSE: "Wolse (월세)",
}

_PRECISION_CAVEATS: dict[Precision, str] = {
    Precision.DONG: (
        "Approximate location (dong): geocoded to the neighborhood level only, "
        "not the exact building."
    ),
    Precision.ROAD: (
        "Approximate location (road): geocoded to a road without a building number."
    ),
    Precision.ROAD_DONG: (
        "Approximate location (road_dong): geocoded to a road within the neighborhood "
        "without an exact building number."
    ),
}


def candidate_key(candidate: Candidate) -> CandidateKey:
    """Return the unique Spec.Candidate key ``(location_id, housing_type, deal)``."""
    return (candidate.location_id, candidate.housing_type, candidate.deal)


def find_candidate_by_key(
    candidates: Sequence[Candidate],
    selected_key: CandidateKey | None,
) -> Candidate | None:
    """Return the candidate matching ``selected_key`` in ``candidates``, or ``None``."""
    if selected_key is None:
        return None
    for cand in candidates:
        if candidate_key(cand) == selected_key:
            return cand
    return None


def precision_caveat(precision: Precision) -> str | None:
    """Return a subtle caveat string when geocoding ``Precision`` is approximate, else ``None``."""
    return _PRECISION_CAVEATS.get(precision)


@dataclass(frozen=True, slots=True)
class InspectionAttribute:
    """A single user-relevant attribute surfaced on a Candidate inspection card."""

    key: str
    label: str
    value: str
    constraint_note: str | None = None


@dataclass(frozen=True, slots=True)
class CommuteFitItem:
    """How a Candidate fits a single active ``CommuteConstraint``."""

    label: str
    max_travel_minutes: int
    priority: Priority
    transport_mode: TransportMode
    satisfied: bool


@dataclass(frozen=True, slots=True)
class NeighborhoodAssessment:
    """Optional qualitative neighborhood assessment for a selected ``Candidate`` (Feature 4 seam)."""

    summary: str
    highlights: tuple[str, ...] = ()
    concerns: tuple[str, ...] = ()


class NeighborhoodAssessmentStatus(StrEnum):
    """Lifecycle status of qualitative neighborhood assessment for the selected Candidate."""

    IDLE = "idle"
    READY = "ready"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class NeighborhoodAssessmentState:
    """Display state for an on-demand qualitative neighborhood assessment."""

    status: NeighborhoodAssessmentStatus = NeighborhoodAssessmentStatus.IDLE
    assessment: NeighborhoodAssessment | None = None
    error: str | None = None

    def __post_init__(self) -> None:
        if self.status is NeighborhoodAssessmentStatus.READY and self.assessment is None:
            raise ValueError(
                "NeighborhoodAssessmentState with READY status requires a non-None assessment."
            )


@dataclass(frozen=True, slots=True)
class CandidateInspection:
    """User-driven inspection view for a selected ``Candidate``."""

    candidate: Candidate
    title: str
    address: str
    attributes: tuple[InspectionAttribute, ...]
    commute_fits: tuple[CommuteFitItem, ...]
    precision_caveat: str | None


def _has_active_budget(budget: Budget) -> bool:
    return (
        budget.max_sale is not None
        or budget.max_deposit is not None
        or budget.max_monthly_rent is not None
    )


def _format_price(candidate: Candidate) -> str:
    if candidate.deal is Deal.WOLSE:
        return (
            f"{candidate.latest_amount_manwon:,}만원 / "
            f"월 {candidate.latest_monthly_rent_manwon:,}만원"
        )
    return f"{candidate.latest_amount_manwon:,}만원"


def _budget_constraint_note(candidate: Candidate, budget: Budget) -> str | None:
    if candidate.deal is Deal.SALE and budget.max_sale is not None:
        status = "within" if candidate.latest_amount_manwon <= budget.max_sale else "above"
        return f"{status} ≤ {budget.max_sale:,}만원"
    if candidate.deal is Deal.JEONSE and budget.max_deposit is not None:
        status = "within" if candidate.latest_amount_manwon <= budget.max_deposit else "above"
        return f"{status} ≤ {budget.max_deposit:,}만원"
    if candidate.deal is Deal.WOLSE:
        parts: list[str] = []
        if budget.max_deposit is not None:
            dep_status = (
                "within" if candidate.latest_amount_manwon <= budget.max_deposit else "above"
            )
            parts.append(f"{dep_status} deposit ≤ {budget.max_deposit:,}만원")
        if budget.max_monthly_rent is not None:
            rent_status = (
                "within"
                if candidate.latest_monthly_rent_manwon <= budget.max_monthly_rent
                else "above"
            )
            parts.append(f"{rent_status} rent ≤ {budget.max_monthly_rent:,}만원")
        if parts:
            return ", ".join(parts)
    return None


def build_candidate_inspection(
    candidate: Candidate,
    *,
    criteria: SearchCriteria,
    answered_topics: frozenset[QuestionTopic],
) -> CandidateInspection:
    """Project a ``Candidate`` strictly to the attributes the user cared about.

    Only attributes whose ``QuestionTopic`` was answered or whose constraint is active in
    ``criteria`` are included. Unrequested statistical summaries (such as transaction counts)
    are intentionally omitted.
    """
    title = (
        candidate.building_name
        or candidate.address
        or f"Location #{candidate.location_id}"
    )

    attributes: list[InspectionAttribute] = []

    if QuestionTopic.BUDGET in answered_topics or _has_active_budget(criteria.budget):
        attributes.append(
            InspectionAttribute(
                key="price",
                label="Price",
                value=_format_price(candidate),
                constraint_note=_budget_constraint_note(candidate, criteria.budget),
            )
        )

    if QuestionTopic.DEAL in answered_topics or criteria.deals is not None:
        attributes.append(
            InspectionAttribute(
                key="deal",
                label="Deal",
                value=_DEAL_DISPLAY[candidate.deal],
            )
        )

    if QuestionTopic.HOUSING_TYPE in answered_topics or criteria.housing_types is not None:
        attributes.append(
            InspectionAttribute(
                key="housing_type",
                label="Housing type",
                value=_HOUSING_DISPLAY[candidate.housing_type],
            )
        )

    if QuestionTopic.FLOOR_SPACE in answered_topics or criteria.min_floor_space is not None:
        floor_val = (
            f"{candidate.latest_floor_space:.1f} m²"
            if candidate.latest_floor_space is not None
            else "Not recorded"
        )
        floor_note: str | None = None
        if criteria.min_floor_space is not None and candidate.latest_floor_space is not None:
            floor_status = (
                "meets" if candidate.latest_floor_space >= criteria.min_floor_space else "below"
            )
            floor_note = f"{floor_status} ≥ {criteria.min_floor_space:.1f} m²"
        attributes.append(
            InspectionAttribute(
                key="floor_space",
                label="Floor space",
                value=floor_val,
                constraint_note=floor_note,
            )
        )

    matched_preferred = frozenset(candidate.matched_preferred)
    commute_fits = tuple(
        CommuteFitItem(
            label=c.label,
            max_travel_minutes=c.max_travel_minutes,
            priority=c.priority,
            transport_mode=c.transport_mode,
            satisfied=(
                True
                if c.priority is Priority.REQUIRED
                else c.label in matched_preferred
            ),
        )
        for c in criteria.commute_constraints
    )

    return CandidateInspection(
        candidate=candidate,
        title=title,
        address=candidate.address,
        attributes=tuple(attributes),
        commute_fits=commute_fits,
        precision_caveat=precision_caveat(candidate.precision),
    )
