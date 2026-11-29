"""Pure presentation UI for focused Candidate pin inspection cards."""

from __future__ import annotations

from dataclasses import dataclass

import streamlit as st

from optihome.domain import (
    CandidateInspection,
    NeighborhoodAssessment,
    NeighborhoodAssessmentState,
    NeighborhoodAssessmentStatus,
)


@dataclass(frozen=True, slots=True)
class CandidateInspectionAction:
    """User action emitted by the focused ``Candidate`` inspection card."""

    close_clicked: bool = False
    assess_neighborhood_clicked: bool = False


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

    candidate = inspection.candidate
    btn_key = (
        f"generate_neighborhood_assessment_"
        f"{candidate.location_id}_{candidate.housing_type.value}_{candidate.deal.value}"
    )
    return st.button("Generate neighborhood assessment", key=btn_key)


def render_candidate_inspection_card(
    inspection: CandidateInspection,
    *,
    neighborhood_assessment: NeighborhoodAssessmentState | None = None,
) -> CandidateInspectionAction:
    """Render a focused inspection card for a selected ``Candidate`` and return user actions."""
    assessment_state = (
        neighborhood_assessment
        if neighborhood_assessment is not None
        else NeighborhoodAssessmentState()
    )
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

    return CandidateInspectionAction(
        close_clicked=close_clicked,
        assess_neighborhood_clicked=assess_clicked,
    )
