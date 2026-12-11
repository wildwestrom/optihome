"""Streamlit entrypoint for OptiHome's adaptive guided wizard and persistent map."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import streamlit as st

from optihome.app.runtime import OptiHomeRuntime
from optihome.app.wizard import WizardController, WizardState
from optihome.domain import (
    MAX_CANDIDATES,
    MIN_CANDIDATES,
    Candidate,
    CandidateKey,
    CandidateSelectionSource,
    RelaxationStatus,
    SearchOutcome,
    SearchResult,
    candidate_key,
)
from optihome.ui.inspection import render_candidate_inspection_card
from optihome.ui.map import (
    DEFAULT_MAX_MAP_MARKERS,
    map_click_signature,
    render_map,
    resolve_clicked_candidate,
)
from optihome.ui.wizard import (
    render_active_constraints,
    render_ranked_results,
    render_wizard_card,
)

_OUTCOME_LABELS: dict[SearchOutcome, str] = {
    SearchOutcome.TOO_FEW: f"Too few candidates (< {MIN_CANDIDATES})",
    SearchOutcome.TARGET_REACHED: f"Target reached ({MIN_CANDIDATES}–{MAX_CANDIDATES} or topics done)",
    SearchOutcome.TOO_MANY: f"Too many candidates (> {MAX_CANDIDATES})",
}


@st.cache_resource(max_entries=1, on_release=lambda runtime: runtime.shutdown(wait=False))
def get_runtime() -> OptiHomeRuntime:
    """Construct and cache the single OptiHome runtime composition root."""
    return OptiHomeRuntime()


def _get_injected_runtime() -> OptiHomeRuntime | None:
    injected = st.session_state.get("runtime")
    return injected if isinstance(injected, OptiHomeRuntime) else None


def _get_active_runtime() -> OptiHomeRuntime:
    injected = _get_injected_runtime()
    if injected is not None:
        return injected
    return get_runtime()


def _get_wizard_state() -> WizardState:
    state = st.session_state.get("wizard_state")
    if isinstance(state, WizardState):
        return state
    injected_runtime = _get_injected_runtime()
    initial = (
        injected_runtime.initial_state()
        if injected_runtime is not None
        else WizardController.initial_state()
    )
    st.session_state["wizard_state"] = initial
    return initial


def _consume_new_map_click(
    map_state: Mapping[str, Any],
    candidates: list[Candidate],
) -> Candidate | None:
    click_sig = map_click_signature(map_state)
    if click_sig is None or click_sig == st.session_state.get("last_map_click_sig"):
        return None
    st.session_state["last_map_click_sig"] = click_sig
    return resolve_clicked_candidate(map_state, candidates)


def _select_candidate_and_rerun(
    runtime: OptiHomeRuntime,
    state: WizardState,
    selected_key: CandidateKey | None,
    *,
    source: CandidateSelectionSource | None = None,
) -> None:
    st.session_state["wizard_state"] = runtime.select_candidate(
        state,
        selected_key,
        source=source,
    )
    st.rerun()


def _render_result_summary(
    result: SearchResult,
    resolved_outcome: SearchOutcome | None,
    *,
    max_map_markers: int | None = DEFAULT_MAX_MAP_MARKERS,
) -> None:
    display_outcome = resolved_outcome or result.outcome
    col1, col2, col3 = st.columns(3)
    col1.metric("Candidates", f"{len(result.candidates):,}")
    col2.metric("Matching transactions", f"{result.total_matching_transactions:,}")
    col3.metric("Search outcome", _OUTCOME_LABELS[display_outcome])

    if result.required_intersection_geojson is None:
        st.info("Required commute areas do not overlap — 0 candidates found.")

    parts = [rc.summary_label for rc in result.resolved_constraints]
    if parts:
        st.caption(" | ".join(parts))

    if max_map_markers is not None and len(result.candidates) > max_map_markers:
        st.caption(
            f"Showing top {max_map_markers:,} of {len(result.candidates):,} candidates on the map "
            "— narrow your search in the wizard to inspect all pins."
        )


def _poll_relaxation_into_state(runtime: OptiHomeRuntime, state: WizardState) -> WizardState:
    if state.relaxation_status is not RelaxationStatus.RUNNING:
        return state
    polled = runtime.poll_relaxation(state)
    if polled is not state:
        st.session_state["wizard_state"] = polled
    return polled


@st.fragment(run_every=0.5)
def _background_relaxation_poller() -> None:
    state = _get_wizard_state()
    if state.relaxation_status is not RelaxationStatus.RUNNING:
        return
    runtime = _get_active_runtime()
    polled = _poll_relaxation_into_state(runtime, state)
    if polled is not state:
        st.rerun()


def run() -> None:
    """Render the OptiHome Streamlit workspace with adaptive guided wizard and persistent map."""
    st.set_page_config(page_title="OptiHome", layout="wide")
    st.title("OptiHome")

    state = _get_wizard_state()
    if state.relaxation_status is RelaxationStatus.RUNNING:
        state = _poll_relaxation_into_state(_get_active_runtime(), state)

    wizard_col, map_col = st.columns([5, 7], gap="large")

    with wizard_col:
        action = render_wizard_card(state)
        if action.reset_clicked:
            st.session_state["wizard_state"] = _get_active_runtime().reset_session(state)
            st.session_state.pop("last_map_click_sig", None)
            st.rerun()
        elif action.submitted_text is not None:
            runtime = _get_active_runtime()
            with st.spinner("Updating your search..."):
                st.session_state["wizard_state"] = runtime.submit_reply(
                    state,
                    action.submitted_text,
                )
            st.rerun()

        if state.relaxation_status is RelaxationStatus.RUNNING:
            _background_relaxation_poller()

        render_active_constraints(
            state.criteria,
            locked_relaxations=state.locked_relaxations,
        )

        if (
            state.resolved_outcome is SearchOutcome.TARGET_REACHED
            and state.last_result is not None
            and state.last_result.candidates
        ):
            clicked_ranked_key = render_ranked_results(
                state.last_result,
                selected_candidate_key=state.selected_candidate_key,
            )
            if clicked_ranked_key is not None:
                _select_candidate_and_rerun(
                    _get_active_runtime(),
                    state,
                    clicked_ranked_key,
                    source=CandidateSelectionSource.RANKED_LIST,
                )

    with map_col:
        if state.last_result is not None:
            _render_result_summary(state.last_result, state.resolved_outcome)
            rendered_selected_key = state.selected_candidate_key
            map_state = render_map(
                resolved_constraints=state.last_result.resolved_constraints,
                required_intersection_geojson=state.last_result.required_intersection_geojson,
                candidates=state.last_result.candidates,
                selected_candidate_key=rendered_selected_key,
            )
            clicked_candidate = _consume_new_map_click(
                map_state,
                state.last_result.candidates,
            )
            if clicked_candidate is not None:
                next_key = candidate_key(clicked_candidate)
                if next_key != rendered_selected_key:
                    _select_candidate_and_rerun(
                        _get_active_runtime(),
                        state,
                        next_key,
                        source=CandidateSelectionSource.MAP_PIN,
                    )

            if rendered_selected_key is not None:
                runtime = _get_active_runtime()
                inspection = runtime.inspect_candidate(state)
                if inspection is None:
                    _select_candidate_and_rerun(runtime, state, None)
                else:
                    inspection_action = render_candidate_inspection_card(
                        inspection,
                        neighborhood_assessment=state.neighborhood_assessment,
                        live_listings=state.live_listings,
                    )
                    if inspection_action.close_clicked:
                        _select_candidate_and_rerun(runtime, state, None)
                    elif inspection_action.assess_neighborhood_clicked:
                        with st.spinner("Generating neighborhood assessment..."):
                            st.session_state["wizard_state"] = runtime.assess_neighborhood(state)
                        st.rerun()
                    elif (
                        inspection_action.fetch_live_listings_clicked
                        or inspection_action.refresh_live_listings_clicked
                    ):
                        force_refresh = inspection_action.refresh_live_listings_clicked
                        spinner_text = (
                            "Refreshing live listings..."
                            if force_refresh
                            else "Checking live listings..."
                        )
                        with st.spinner(spinner_text):
                            st.session_state["wizard_state"] = runtime.fetch_live_listings(
                                state,
                                force_refresh=force_refresh,
                            )
                        st.rerun()
        else:
            render_map()


if __name__ == "__main__":
    run()
