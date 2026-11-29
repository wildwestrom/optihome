"""Focused single-step adaptive guided wizard UI components."""

from __future__ import annotations

from dataclasses import dataclass

import streamlit as st

from optihome.app.wizard import WizardState
from optihome.domain import (
    MAX_CANDIDATES,
    Candidate,
    CandidateKey,
    Deal,
    HousingType,
    QuestionTopic,
    RelaxationAction,
    RelaxationMode,
    RelaxationStatus,
    SearchCriteria,
    SearchOutcome,
    SearchResult,
    candidate_key,
)
from optihome.ui.map import DEFAULT_MAX_MAP_MARKERS

_RELAXATION_ACTION_LABELS: dict[RelaxationAction, str] = {
    RelaxationAction.EXPAND_COMMUTE: "Commute time",
    RelaxationAction.INCREASE_BUDGET: "Budget",
    RelaxationAction.BROADEN_HOUSING_TYPES: "Housing type",
    RelaxationAction.BROADEN_DEALS: "Deal type",
    RelaxationAction.LOWER_MIN_FLOOR_SPACE: "Floor space",
}

_TOPIC_TITLES: dict[QuestionTopic, str] = {
    QuestionTopic.COMMUTE: "Commute Destination",
    QuestionTopic.BUDGET: "Budget Limits",
    QuestionTopic.DEAL: "Deal Type",
    QuestionTopic.HOUSING_TYPE: "Housing Type",
    QuestionTopic.FLOOR_SPACE: "Minimum Floor Space",
    QuestionTopic.EXTRA_COMMUTE: "Additional Destinations",
}

_HOUSING_LABELS: dict[HousingType, str] = {
    HousingType.APARTMENT: "Apartment (아파트)",
    HousingType.VILLA: "Villa (연립다세대)",
    HousingType.DETACHED: "Detached (단독다가구)",
    HousingType.OFFICETEL: "Officetel (오피스텔)",
}

_DEAL_LABELS: dict[Deal, str] = {
    Deal.SALE: "Sale (매매)",
    Deal.JEONSE: "Jeonse (전세)",
    Deal.WOLSE: "Wolse (월세)",
}


@dataclass(frozen=True, slots=True)
class WizardAction:
    """User action emitted by the guided wizard step card."""

    submitted_text: str | None = None
    reset_clicked: bool = False


def _step_heading(state: WizardState) -> str:
    if state.resolved_outcome is SearchOutcome.TARGET_REACHED:
        return f"Step {state.step_number} · Results Ready"
    if state.resolved_outcome is SearchOutcome.TOO_FEW:
        return f"Step {state.step_number} · Sparse Results"
    if state.current_topic is not None:
        return f"Step {state.step_number} · {_TOPIC_TITLES[state.current_topic]}"
    return f"Step {state.step_number}"


def _format_candidate_price(candidate: Candidate) -> str:
    if candidate.deal is Deal.WOLSE:
        return (
            f"{candidate.latest_amount_manwon:,}만원 / "
            f"월 {candidate.latest_monthly_rent_manwon:,}만원"
        )
    return f"{candidate.latest_amount_manwon:,}만원"


def render_wizard_card(state: WizardState) -> WizardAction:
    """Render the single-step guided wizard card with open-ended text input."""
    with st.container(border=True):
        st.caption(_step_heading(state))
        st.markdown(state.current_prompt)

        if state.relaxation_status is RelaxationStatus.RUNNING:
            st.info(
                "Exploring constraint relaxations in the background — tell me what you're "
                "willing to compromise on, or wait a moment for suggestions."
            )
        elif (
            state.relaxation_status is RelaxationStatus.READY
            and state.pending_relaxation is not None
        ):
            attempt = state.pending_relaxation
            mode_label = (
                "Auto-applied background easing"
                if attempt.mode is RelaxationMode.AUTO_APPLY
                else "Proposed constraint easing"
            )
            delta_label = (
                f"+{attempt.additional_candidates} candidates "
                f"(total {len(attempt.result.candidates):,})"
                if attempt.additional_candidates > 0
                else "no additional candidates found"
            )
            details = "\n".join(f"- {desc}" for desc in attempt.descriptions)
            st.info(f"**{mode_label} ({delta_label})**\n{details}")
        elif state.relaxation_status is RelaxationStatus.FAILED and state.relaxation_error:
            st.warning(f"Background relaxation unavailable: {state.relaxation_error}")

        if state.error_message:
            st.error(state.error_message)

        button_label = (
            "Update search"
            if state.resolved_outcome in (SearchOutcome.TARGET_REACHED, SearchOutcome.TOO_FEW)
            else "Continue"
        )
        placeholder = (
            "e.g. Keep the longer commute, but revert my budget and lock it — or type 'accept'"
            if state.resolved_outcome is SearchOutcome.TOO_FEW
            else (
                "e.g. I work at 서울특별시 강남구 테헤란로 152 within 30 minutes, "
                "jeonse apartment under 5억, at least 59m²"
            )
        )
        with st.form("wizard_step_form", clear_on_submit=True):
            reply = st.text_area(
                "Your reply",
                placeholder=placeholder,
                height=96,
                label_visibility="collapsed",
            )
            submitted = st.form_submit_button(
                button_label,
                type="primary",
                use_container_width=True,
            )

        reset_clicked = st.button("Start over", use_container_width=True)

    return WizardAction(
        submitted_text=reply if submitted else None,
        reset_clicked=reset_clicked,
    )


def render_active_constraints(
    criteria: SearchCriteria,
    *,
    locked_relaxations: frozenset[RelaxationAction] = frozenset(),
) -> None:
    """Render a live summary card of all currently active search constraints."""
    with st.container(border=True):
        st.subheader("Active Constraints")

        if criteria.commute_constraints:
            commute_lines = [
                f"- **[{c.priority.value.title()}] {c.label}**: {c.destination_query} "
                f"({c.max_travel_minutes}m, {c.transport_mode.value.replace('_', ' ')})"
                for c in criteria.commute_constraints
            ]
            st.markdown("**Commute**\n" + "\n".join(commute_lines))
        else:
            st.markdown("**Commute:** _Not set yet_")

        budget_parts: list[str] = []
        if criteria.budget.max_sale is not None:
            budget_parts.append(f"Sale ≤ {criteria.budget.max_sale:,}만원")
        if criteria.budget.max_deposit is not None:
            budget_parts.append(f"Deposit ≤ {criteria.budget.max_deposit:,}만원")
        if criteria.budget.max_monthly_rent is not None:
            budget_parts.append(f"Monthly rent ≤ {criteria.budget.max_monthly_rent:,}만원")
        budget_text = " · ".join(budget_parts) if budget_parts else "_No limit_"
        st.markdown(f"**Budget:** {budget_text}")

        deals_text = (
            ", ".join(_DEAL_LABELS[d] for d in criteria.deals)
            if criteria.deals is not None
            else "_Any_"
        )
        housing_text = (
            ", ".join(_HOUSING_LABELS[h] for h in criteria.housing_types)
            if criteria.housing_types is not None
            else "_Any_"
        )
        floor_text = (
            f"≥ {criteria.min_floor_space:.1f} m²"
            if criteria.min_floor_space is not None
            else "_Any_"
        )
        st.markdown(
            f"**Deal:** {deals_text}  \n"
            f"**Housing:** {housing_text}  \n"
            f"**Floor space:** {floor_text}"
        )

        if locked_relaxations:
            locked_names = ", ".join(
                _RELAXATION_ACTION_LABELS[a]
                for a in RelaxationAction
                if a in locked_relaxations
            )
            st.caption(f"Locked against automatic relaxation: {locked_names}")


def render_ranked_results(
    result: SearchResult,
    *,
    max_display: int = MAX_CANDIDATES,
    max_map_markers: int | None = DEFAULT_MAX_MAP_MARKERS,
    selected_candidate_key: CandidateKey | None = None,
) -> CandidateKey | None:
    """Render ranked candidate listings once ``SearchOutcome.TARGET_REACHED`` is reached.

    Returns the ``CandidateKey`` of the ranked candidate whose Inspect button was
    clicked on this render, or ``None`` if no ranked candidate was clicked.
    """
    clicked_key: CandidateKey | None = None
    with st.container(border=True):
        st.subheader("Ranked Candidates")
        total = len(result.candidates)
        is_map_capped = max_map_markers is not None and total > max_map_markers
        if total > max_display:
            map_note = (
                f"top {max_map_markers:,} shown on map"
                if is_map_capped and max_map_markers is not None
                else f"all {total:,} shown on map"
            )
            st.caption(
                f"Showing top {max_display} ranked candidates out of {total:,} ({map_note})."
            )
        elif is_map_capped and max_map_markers is not None:
            st.caption(
                f"Showing all {total:,} ranked candidates "
                f"(top {max_map_markers:,} shown on map)."
            )
        else:
            st.caption(f"Showing all {total:,} ranked candidates.")

        for rank, cand in enumerate(result.candidates[:max_display], start=1):
            name = cand.building_name or cand.address or f"Location #{cand.location_id}"
            area = f"{cand.latest_floor_space:.1f} m²" if cand.latest_floor_space else "N/A"
            preferred_suffix = (
                f" · Preferred: {', '.join(cand.matched_preferred)}"
                if cand.matched_preferred
                else ""
            )
            cand_key = candidate_key(cand)
            is_selected = cand_key == selected_candidate_key
            btn_key = (
                f"inspect_ranked_{cand.location_id}_"
                f"{cand.housing_type.value}_{cand.deal.value}"
            )

            info_col, action_col = st.columns([7, 3], vertical_alignment="center")
            with info_col:
                st.markdown(
                    f"**{rank}. {name}**  \n"
                    f"{cand.address} · {cand.housing_type.value} · {cand.deal.value}  \n"
                    f"{_format_candidate_price(cand)} · {area}{preferred_suffix}"
                )
            with action_col:
                if st.button(
                    "Inspecting" if is_selected else "Inspect",
                    key=btn_key,
                    disabled=is_selected,
                    use_container_width=True,
                ):
                    clicked_key = cand_key

    return clicked_key
