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
)

_DEAL_LABELS: dict[Deal, str] = {
    Deal.SALE: "Sale (매매)",
    Deal.JEONSE: "Jeonse (전세)",
    Deal.WOLSE: "Wolse (월세)",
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
    st.markdown(f"**Neighborhood Assessment**  \n{assessment.summary}")
    if assessment.highlights:
        lines = "\n".join(f"- {item}" for item in assessment.highlights)
        st.markdown(f"**Highlights**\n{lines}")
    if assessment.concerns:
        lines = "\n".join(f"- {item}" for item in assessment.concerns)
        st.markdown(f"**Considerations**\n{lines}")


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
        st.info("No neighborhood assessment available for this candidate.")
        return False

    if status is NeighborhoodAssessmentStatus.FAILED:
        detail = neighborhood_assessment.error or "Unknown error."
        st.warning(f"Neighborhood assessment unavailable: {detail}")

    btn_key = f"generate_neighborhood_assessment_{_candidate_widget_suffix(inspection)}"
    return st.button("Generate neighborhood assessment", key=btn_key)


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
        parts.append(f"[Naver Land]({url})")
    return "- " + " · ".join(parts)


def _render_live_listings_refresh_footer(
    live_listings: LiveListingsState,
    suffix: str,
    *,
    button_label: str = "Refresh listings",
) -> tuple[bool, bool]:
    if live_listings.fetched_at:
        st.caption(f"Last updated: {live_listings.fetched_at}")
    refresh_clicked = st.button(button_label, key=f"refresh_live_listings_{suffix}")
    return False, refresh_clicked


def _render_live_listings_section(
    inspection: CandidateInspection,
    live_listings: LiveListingsState,
) -> tuple[bool, bool]:
    """Render the live listings section and return ``(fetch_clicked, refresh_clicked)``."""
    st.markdown("**Live Listings**")
    suffix = _candidate_widget_suffix(inspection)
    status = live_listings.status

    if status is LiveListingsStatus.READY:
        if live_listings.listings:
            lines = [_format_live_listing_line(item) for item in live_listings.listings]
            st.markdown("\n".join(lines))
        elif live_listings.total_cached_count > 0:
            st.info(
                f"Found {live_listings.total_cached_count} active listing(s) at this building, "
                "but none match your current search criteria."
            )
        else:
            st.info("No active live listings currently found for this building.")
        return _render_live_listings_refresh_footer(live_listings, suffix)

    if status is LiveListingsStatus.UNAVAILABLE:
        st.info("No Naver Land listings were matched for this building and housing type.")
        return _render_live_listings_refresh_footer(live_listings, suffix)

    if status is LiveListingsStatus.FAILED:
        detail = live_listings.error or "Unknown error."
        st.warning(f"Live listings unavailable: {detail}")
        return _render_live_listings_refresh_footer(
            live_listings,
            suffix,
            button_label="Retry live listings",
        )

    fetch_clicked = st.button("Check live listings", key=f"fetch_live_listings_{suffix}")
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
                "Close",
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
                mode_label = fit.transport_mode.value.replace("_", " ")
                status = "Within limit" if fit.satisfied else "Outside limit"
                commute_lines.append(
                    f"- **[{fit.priority.value.title()}] {fit.label}** "
                    f"(≤ {fit.max_travel_minutes}m, {mode_label}): {status}"
                )
            st.markdown("**Commute Fit**\n" + "\n".join(commute_lines))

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
