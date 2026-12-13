"""Pure domain projection for user-driven Candidate inspection cards."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from optihome.domain.formatting import format_deal_price, format_manwon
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
    HousingType.APARTMENT: "아파트",
    HousingType.VILLA: "연립·다세대",
    HousingType.OFFICETEL: "오피스텔",
}

_DEAL_DISPLAY: dict[Deal, str] = {
    Deal.SALE: "매매",
    Deal.JEONSE: "전세",
    Deal.WOLSE: "월세",
}

_PRECISION_CAVEATS: dict[Precision, str] = {
    Precision.DONG: (
        "대략적 위치 (동 단위): 정확한 건물 위치가 아닌 행정동 기준으로 좌표가 매핑되었습니다."
    ),
    Precision.ROAD: (
        "대략적 위치 (도로명 단위): 건물 번호 없이 도로명 기준으로 좌표가 매핑되었습니다."
    ),
    Precision.ROAD_DONG: (
        "대략적 위치 (동·도로명 단위): 정확한 건물 번호 없이 동 내 도로명 기준으로 좌표가 매핑되었습니다."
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
    travel_minutes: int | None = None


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
    return format_deal_price(
        candidate.deal,
        candidate.latest_amount_manwon,
        candidate.latest_monthly_rent_manwon,
    )


def _budget_constraint_note(candidate: Candidate, budget: Budget) -> str | None:
    if candidate.deal is Deal.SALE and budget.max_sale is not None:
        status = "예산 이내" if candidate.latest_amount_manwon <= budget.max_sale else "예산 초과"
        return f"{status} (≤ {format_manwon(budget.max_sale)})"
    if candidate.deal is Deal.JEONSE and budget.max_deposit is not None:
        status = "예산 이내" if candidate.latest_amount_manwon <= budget.max_deposit else "예산 초과"
        return f"{status} (≤ {format_manwon(budget.max_deposit)})"
    if candidate.deal is Deal.WOLSE:
        parts: list[str] = []
        if budget.max_deposit is not None:
            dep_status = (
                "이내" if candidate.latest_amount_manwon <= budget.max_deposit else "초과"
            )
            parts.append(f"보증금 {dep_status} (≤ {format_manwon(budget.max_deposit)})")
        if budget.max_monthly_rent is not None:
            rent_status = (
                "이내"
                if candidate.latest_monthly_rent_manwon <= budget.max_monthly_rent
                else "초과"
            )
            parts.append(f"월세 {rent_status} (≤ {format_manwon(budget.max_monthly_rent)})")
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
        or f"위치 #{candidate.location_id}"
    )

    attributes: list[InspectionAttribute] = []

    if QuestionTopic.BUDGET in answered_topics or _has_active_budget(criteria.budget):
        attributes.append(
            InspectionAttribute(
                key="price",
                label="가격",
                value=_format_price(candidate),
                constraint_note=_budget_constraint_note(candidate, criteria.budget),
            )
        )

    if QuestionTopic.DEAL in answered_topics or criteria.deals is not None:
        attributes.append(
            InspectionAttribute(
                key="deal",
                label="거래 유형",
                value=_DEAL_DISPLAY[candidate.deal],
            )
        )

    if QuestionTopic.HOUSING_TYPE in answered_topics or criteria.housing_types is not None:
        attributes.append(
            InspectionAttribute(
                key="housing_type",
                label="주택 유형",
                value=_HOUSING_DISPLAY[candidate.housing_type],
            )
        )

    if QuestionTopic.FLOOR_SPACE in answered_topics or criteria.min_floor_space is not None:
        floor_val = (
            f"{candidate.latest_floor_space:.1f} m²"
            if candidate.latest_floor_space is not None
            else "정보 없음"
        )
        floor_note: str | None = None
        if criteria.min_floor_space is not None and candidate.latest_floor_space is not None:
            floor_status = (
                "충족" if candidate.latest_floor_space >= criteria.min_floor_space else "미달"
            )
            floor_note = f"{floor_status} (≥ {criteria.min_floor_space:.1f} m²)"
        attributes.append(
            InspectionAttribute(
                key="floor_space",
                label="전용면적",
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
            travel_minutes=candidate.commute_minutes_for(c.label),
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
