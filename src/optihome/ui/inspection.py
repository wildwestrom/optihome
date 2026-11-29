"""Focused Candidate pin inspection card UI and Feature 4 extension seam."""

from __future__ import annotations

from typing import Protocol

import streamlit as st

from optihome.domain import (
    Candidate,
    CandidateInspection,
    NeighborhoodAssessment,
    SearchCriteria,
)
from optihome.ports import NeighborhoodAssessmentError, NeighborhoodAssessor


class NeighborhoodPanelRenderer(Protocol):
    """UI extension seam for plugging an optional qualitative neighborhood assessment panel."""

    def __call__(self, candidate: Candidate, *, criteria: SearchCriteria) -> None:
        """Render a qualitative neighborhood assessment panel for ``candidate``."""
        ...


def render_neighborhood_assessment(assessment: NeighborhoodAssessment) -> None:
    """Render a ``NeighborhoodAssessment`` inside the inspection card."""
    st.markdown(f"**Neighborhood Assessment**  \n{assessment.summary}")
    if assessment.highlights:
        lines = "\n".join(f"- {item}" for item in assessment.highlights)
        st.markdown(f"**Highlights**\n{lines}")
    if assessment.concerns:
        lines = "\n".join(f"- {item}" for item in assessment.concerns)
        st.markdown(f"**Considerations**\n{lines}")


def make_neighborhood_panel(assessor: NeighborhoodAssessor) -> NeighborhoodPanelRenderer:
    """Adapt a ``NeighborhoodAssessor`` port into a ``NeighborhoodPanelRenderer``."""

    def _render(candidate: Candidate, *, criteria: SearchCriteria) -> None:
        try:
            assessment = assessor.assess(candidate, criteria=criteria)
        except NeighborhoodAssessmentError as exc:
            st.warning(f"Neighborhood assessment unavailable: {exc}")
            return
        if assessment is not None:
            render_neighborhood_assessment(assessment)

    return _render


def render_candidate_inspection_card(
    inspection: CandidateInspection,
    *,
    criteria: SearchCriteria,
    neighborhood_panel: NeighborhoodPanelRenderer | None = None,
) -> bool:
    """Render a focused inspection card for a selected ``Candidate``.

    Returns ``True`` if the user clicked the Close button.
    """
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
                use_container_width=True,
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

        if neighborhood_panel is not None:
            st.divider()
            neighborhood_panel(inspection.candidate, criteria=criteria)

    return close_clicked
