"""Pure presentation UI for focused Candidate pin inspection cards."""

from __future__ import annotations

import math
from dataclasses import dataclass

import streamlit as st

from optihome.domain import (
    CandidateInspection,
    Deal,
    LiveListing,
    LiveListingsState,
    LiveListingsStatus,
    NeighborhoodAssessment,
    NeighborhoodAssessmentState,
    NeighborhoodAssessmentStatus,
    Priority,
    TransportMode,
)

_DEAL_LABELS: dict[Deal, str] = {
    Deal.SALE: "매매",
    Deal.JEONSE: "전세",
    Deal.WOLSE: "월세",
}

_TRANSPORT_LABELS: dict[TransportMode, str] = {
    TransportMode.PUBLIC_TRANSPORT: "대중교통",
    TransportMode.DRIVING: "자가용",
    TransportMode.WALKING: "도보",
    TransportMode.CYCLING: "자전거",
}

_PRIORITY_LABELS: dict[Priority, str] = {
    Priority.REQUIRED: "필수",
    Priority.PREFERRED: "선호",
}


@dataclass(frozen=True, slots=True)
class CandidateInspectionAction:
    """User action emitted by the focused ``Candidate`` inspection card."""

    close_clicked: bool = False
    assess_neighborhood_clicked: bool = False
    fetch_live_listings_clicked: bool = False
    refresh_live_listings_clicked: bool = False


def _candidate_widget_suffix(inspection: CandidateInspection) -> str:
    candidate = inspection.candidate
    return f"{candidate.location_id}_{candidate.housing_type.value}_{candidate.deal.value}"


def render_neighborhood_assessment(assessment: NeighborhoodAssessment) -> None:
    """Render a ``NeighborhoodAssessment`` inside the inspection card."""
    st.markdown(f"**주변 환경 분석**  \n{assessment.summary}")
    if assessment.highlights:
        lines = "\n".join(f"- {item}" for item in assessment.highlights)
        st.markdown(f"**장점**\n{lines}")
    if assessment.concerns:
        lines = "\n".join(f"- {item}" for item in assessment.concerns)
        st.markdown(f"**고려 사항**\n{lines}")


def _render_neighborhood_section(
    inspection: CandidateInspection,
    neighborhood_assessment: NeighborhoodAssessmentState,
) -> bool:
    """Render the neighborhood assessment section and return whether generation was requested."""
    status = neighborhood_assessment.status
    if (
        status is NeighborhoodAssessmentStatus.READY
        and neighborhood_assessment.assessment is not None
    ):
        render_neighborhood_assessment(neighborhood_assessment.assessment)
        return False

    if status is NeighborhoodAssessmentStatus.UNAVAILABLE:
        st.info("이 후보 단지의 주변 환경 분석 정보가 아직 없어요.")
        return False

    if status is NeighborhoodAssessmentStatus.FAILED:
        detail = neighborhood_assessment.error or "알 수 없는 오류가 발생했어요."
        st.warning(f"주변 환경 분석을 불러오지 못했어요: {detail}")

    btn_key = f"generate_neighborhood_assessment_{_candidate_widget_suffix(inspection)}"
    return st.button("주변 환경 분석 생성", key=btn_key)


def _format_live_listing_price(listing: LiveListing) -> str:
    if listing.deal is Deal.WOLSE:
        return f"{listing.amount_manwon:,}만원 / 월 {listing.monthly_rent_manwon:,}만원"
    return f"{listing.amount_manwon:,}만원"


def _format_live_listing_line(listing: LiveListing) -> str:
    parts = [
        f"**{_DEAL_LABELS[listing.deal]}**",
        _format_live_listing_price(listing),
    ]
    if listing.floor_space_m2 is not None and not math.isnan(listing.floor_space_m2):
        parts.append(f"{listing.floor_space_m2:.1f} m²")
    floor = listing.floor_info.strip()
    if floor:
        parts.append(floor)
    url = listing.listing_url.strip()
    if url:
        parts.append(f"[네이버 부동산]({url})")
    return "- " + " · ".join(parts)


def _render_live_listings_refresh_footer(
    live_listings: LiveListingsState,
    suffix: str,
    *,
    button_label: str = "매물 새로고침",
) -> tuple[bool, bool]:
    if live_listings.fetched_at:
        st.caption(f"최근 업데이트: {live_listings.fetched_at}")
    refresh_clicked = st.button(button_label, key=f"refresh_live_listings_{suffix}")
    return False, refresh_clicked


def _render_live_listings_section(
    inspection: CandidateInspection,
    live_listings: LiveListingsState,
) -> tuple[bool, bool]:
    """Render the live listings section and return ``(fetch_clicked, refresh_clicked)``."""
    st.markdown("**실시간 매물**")
    suffix = _candidate_widget_suffix(inspection)
    status = live_listings.status

    if status is LiveListingsStatus.READY:
        if live_listings.listings:
            lines = [_format_live_listing_line(item) for item in live_listings.listings]
            st.markdown("\n".join(lines))
        elif live_listings.total_cached_count > 0:
            st.info(
                f"이 건물에서 {live_listings.total_cached_count}개의 실시간 매물을 찾았지만, "
                "현재 검색 조건에 맞는 매물이 없어요."
            )
        else:
            st.info("현재 이 건물에 등록된 실시간 매물이 없어요.")
        return _render_live_listings_refresh_footer(live_listings, suffix)

    if status is LiveListingsStatus.UNAVAILABLE:
        st.info("이 건물 및 주택 유형과 일치하는 네이버 부동산 매물을 찾지 못했어요.")
        return _render_live_listings_refresh_footer(live_listings, suffix)

    if status is LiveListingsStatus.FAILED:
        detail = live_listings.error or "알 수 없는 오류가 발생했어요."
        st.warning(f"실시간 매물을 불러오지 못했어요: {detail}")
        return _render_live_listings_refresh_footer(
            live_listings,
            suffix,
            button_label="실시간 매물 다시 시도",
        )

    fetch_clicked = st.button("실시간 매물 확인", key=f"fetch_live_listings_{suffix}")
    return fetch_clicked, False


def render_candidate_inspection_card(
    inspection: CandidateInspection,
    *,
    neighborhood_assessment: NeighborhoodAssessmentState | None = None,
    live_listings: LiveListingsState | None = None,
) -> CandidateInspectionAction:
    """Render a focused inspection card for a selected ``Candidate`` and return user actions."""
    assessment_state = (
        neighborhood_assessment
        if neighborhood_assessment is not None
        else NeighborhoodAssessmentState()
    )
    listings_state = live_listings if live_listings is not None else LiveListingsState()
    with st.container(border=True):
        header_col, close_col = st.columns([5, 1])
        with header_col:
            st.subheader(inspection.title)
            if inspection.address and inspection.address != inspection.title:
                st.caption(inspection.address)
        with close_col:
            close_clicked = st.button(
                "닫기",
                key="close_candidate_inspection",
                width="stretch",
            )

        if inspection.precision_caveat is not None:
            st.info(inspection.precision_caveat)

        if inspection.attributes:
            attr_lines: list[str] = []
            for attr in inspection.attributes:
                note_suffix = f" _({attr.constraint_note})_" if attr.constraint_note else ""
                attr_lines.append(f"- **{attr.label}:** {attr.value}{note_suffix}")
            st.markdown("\n".join(attr_lines))

        if inspection.commute_fits:
            commute_lines: list[str] = []
            for fit in inspection.commute_fits:
                mode_label = _TRANSPORT_LABELS.get(
                    fit.transport_mode,
                    fit.transport_mode.value.replace("_", " "),
                )
                priority_label = _PRIORITY_LABELS.get(fit.priority, fit.priority.value)
                status = "조건 충족" if fit.satisfied else "기준 초과"
                duration_part = (
                    f"{fit.travel_minutes}분 · " if fit.travel_minutes is not None else ""
                )
                commute_lines.append(
                    f"- **[{priority_label}] {fit.label}** "
                    f"({fit.max_travel_minutes}분 이내, {mode_label}): {duration_part}{status}"
                )
            st.markdown("**통근 적합도**\n" + "\n".join(commute_lines))

        st.divider()
        assess_clicked = _render_neighborhood_section(inspection, assessment_state)

        st.divider()
        fetch_live_clicked, refresh_live_clicked = _render_live_listings_section(
            inspection,
            listings_state,
        )

    return CandidateInspectionAction(
        close_clicked=close_clicked,
        assess_neighborhood_clicked=assess_clicked,
        fetch_live_listings_clicked=fetch_live_clicked,
        refresh_live_listings_clicked=refresh_live_clicked,
    )
