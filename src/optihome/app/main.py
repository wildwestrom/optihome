"""Streamlit entrypoint for OptiHome's adaptive guided wizard and persistent map."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any, Protocol

import streamlit as st

from optihome.app.runtime import OptiHomeRuntime
from optihome.app.wizard import WizardController, WizardState
from optihome.domain import (
    MAX_CANDIDATES,
    MIN_CANDIDATES,
    Candidate,
    CandidateKey,
    NeighborhoodAssessment,
    RelaxationStatus,
    SearchCriteria,
    SearchOutcome,
    SearchResult,
    build_candidate_inspection,
    candidate_key,
)
from optihome.ports import (
    ClassificationError,
    GeocodingError,
    IsochroneError,
    LLMError,
    NeighborhoodAssessor,
)
from optihome.ui.inspection import (
    NeighborhoodPanelRenderer,
    make_neighborhood_panel,
    make_on_demand_neighborhood_panel,
    render_candidate_inspection_card,
)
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


class _SessionRunner(Protocol):
    def handle_reply(self, state: WizardState, user_text: str) -> WizardState: ...
    def poll_relaxation(self, state: WizardState) -> WizardState: ...
    def reset_session(self, state: WizardState | None = None) -> WizardState: ...


class _InjectedControllerRunner:
    """Compatibility shim for tests injecting ``wizard_controller`` in ``session_state``."""

    def __init__(self, controller: WizardController) -> None:
        self._controller = controller

    def handle_reply(self, state: WizardState, user_text: str) -> WizardState:
        return self._controller.handle_reply(state, user_text)

    def poll_relaxation(self, state: WizardState) -> WizardState:
        return self._controller.poll_relaxation(state)

    def reset_session(self, state: WizardState | None = None) -> WizardState:
        if state is not None:
            self._controller.cancel_relaxation(state)
        return WizardController.initial_state()


class _RuntimeNeighborhoodAssessor:
    """Lazy ``NeighborhoodAssessor`` delegating to the active runtime on demand."""

    def assess(
        self,
        candidate: Candidate,
        *,
        criteria: SearchCriteria,
    ) -> NeighborhoodAssessment | None:
        return _get_active_runtime().assess_neighborhood(candidate, criteria=criteria)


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


def _get_active_runner() -> _SessionRunner:
    injected = st.session_state.get("wizard_controller")
    if isinstance(injected, WizardController):
        return _InjectedControllerRunner(injected)
    return _get_active_runtime()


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


def _get_neighborhood_panel() -> NeighborhoodPanelRenderer:
    panel = st.session_state.get("neighborhood_panel")
    if callable(panel):
        return panel
    assessor: NeighborhoodAssessor | None = st.session_state.get("neighborhood_assessor")
    if assessor is not None and hasattr(assessor, "assess"):
        return make_neighborhood_panel(assessor)
    return make_on_demand_neighborhood_panel(_RuntimeNeighborhoodAssessor())


def _clear_selected_candidate() -> None:
    st.session_state.pop("selected_candidate_key", None)
    st.session_state.pop("last_map_click_sig", None)


def _find_selected_candidate(
    candidates: list[Candidate],
    selected_key: CandidateKey | None,
) -> Candidate | None:
    if selected_key is None:
        return None
    for cand in candidates:
        if candidate_key(cand) == selected_key:
            return cand
    return None


def _sync_selected_candidate(
    map_state: Mapping[str, Any],
    candidates: list[Candidate],
) -> Candidate | None:
    current_selected_key: CandidateKey | None = st.session_state.get("selected_candidate_key")
    click_sig = map_click_signature(map_state)
    if click_sig is not None and click_sig != st.session_state.get("last_map_click_sig"):
        st.session_state["last_map_click_sig"] = click_sig
        clicked = resolve_clicked_candidate(map_state, candidates)
        if clicked is not None:
            current_selected_key = candidate_key(clicked)
            st.session_state["selected_candidate_key"] = current_selected_key

    selected_candidate = _find_selected_candidate(candidates, current_selected_key)
    if selected_candidate is None and current_selected_key is not None:
        st.session_state.pop("selected_candidate_key", None)
    return selected_candidate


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


def _poll_relaxation_into_state(runner: _SessionRunner, state: WizardState) -> WizardState:
    if state.relaxation_status is not RelaxationStatus.RUNNING:
        return state
    polled = runner.poll_relaxation(state)
    if polled is not state:
        st.session_state["wizard_state"] = polled
    return polled


@st.fragment(run_every=0.5)
def _background_relaxation_poller() -> None:
    state = _get_wizard_state()
    if state.relaxation_status is not RelaxationStatus.RUNNING:
        return
    runner = _get_active_runner()
    polled = _poll_relaxation_into_state(runner, state)
    if polled is not state:
        st.rerun()


def run() -> None:
    """Render the OptiHome Streamlit workspace with adaptive guided wizard and persistent map."""
    st.set_page_config(page_title="OptiHome", layout="wide")
    st.title("OptiHome")

    state = _get_wizard_state()
    if state.relaxation_status is RelaxationStatus.RUNNING:
        state = _poll_relaxation_into_state(_get_active_runner(), state)

    wizard_col, map_col = st.columns([5, 7], gap="large")

    with wizard_col:
        action = render_wizard_card(state)
        if action.reset_clicked:
            st.session_state["wizard_state"] = _get_active_runner().reset_session(state)
            _clear_selected_candidate()
            st.rerun()
        elif action.submitted_text is not None:
            runner = _get_active_runner()
            with st.spinner("Updating your search..."):
                try:
                    next_state = runner.handle_reply(state, action.submitted_text)
                except (
                    LLMError,
                    ClassificationError,
                    GeocodingError,
                    IsochroneError,
                    FileNotFoundError,
                    ValueError,
                ) as exc:
                    st.session_state["wizard_state"] = replace(
                        state,
                        error_message=f"Could not process reply: {exc}",
                    )
                else:
                    st.session_state["wizard_state"] = next_state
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
                selected_candidate_key=st.session_state.get("selected_candidate_key"),
            )
            if clicked_ranked_key is not None:
                st.session_state["selected_candidate_key"] = clicked_ranked_key
                st.rerun()

    with map_col:
        if state.last_result is not None:
            _render_result_summary(state.last_result, state.resolved_outcome)
            rendered_selected_key: CandidateKey | None = st.session_state.get(
                "selected_candidate_key"
            )
            map_state = render_map(
                resolved_constraints=state.last_result.resolved_constraints,
                required_intersection_geojson=state.last_result.required_intersection_geojson,
                candidates=state.last_result.candidates,
                selected_candidate_key=rendered_selected_key,
            )
            selected_candidate = _sync_selected_candidate(
                map_state,
                state.last_result.candidates,
            )
            if st.session_state.get("selected_candidate_key") != rendered_selected_key:
                st.rerun()
            if selected_candidate is not None:
                inspection = build_candidate_inspection(
                    selected_candidate,
                    criteria=state.criteria,
                    answered_topics=state.answered_topics,
                )
                close_clicked = render_candidate_inspection_card(
                    inspection,
                    criteria=state.criteria,
                    neighborhood_panel=_get_neighborhood_panel(),
                )
                if close_clicked:
                    st.session_state.pop("selected_candidate_key", None)
                    st.rerun()
        else:
            render_map()


if __name__ == "__main__":
    run()
