"""Streamlit entrypoint for OptiHome's adaptive guided wizard and persistent map."""

from __future__ import annotations

from dataclasses import replace

import streamlit as st

from optihome.adapters import (
    CachedGeocoder,
    CachedIsochroneProvider,
    GeminiLLMClient,
    HousingDBRepository,
    JevClassifier,
    NaverGeocoder,
    SqliteApiCache,
    TravelTimeIsochroneProvider,
)
from optihome.app.search import SearchService
from optihome.app.wizard import WizardController, WizardState
from optihome.domain import (
    MAX_CANDIDATES,
    MIN_CANDIDATES,
    RelaxationStatus,
    SearchOutcome,
    SearchResult,
)
from optihome.ports import ClassificationError, GeocodingError, IsochroneError, LLMError
from optihome.ui.map import render_map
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


@st.cache_resource
def get_search_service() -> SearchService:
    """Construct and cache the default multi-POI search service."""
    api_cache = SqliteApiCache()
    return SearchService(
        geocoder=CachedGeocoder(inner=NaverGeocoder(), cache=api_cache),
        isochrone_provider=CachedIsochroneProvider(
            inner=TravelTimeIsochroneProvider(),
            cache=api_cache,
        ),
        housing_repo=HousingDBRepository(),
    )


@st.cache_resource
def get_wizard_controller() -> WizardController:
    """Construct and cache the default adaptive guided wizard controller."""
    return WizardController(
        search_service=get_search_service(),
        llm=GeminiLLMClient(),
        classifier=JevClassifier(),
    )


def _get_active_controller() -> WizardController:
    injected = st.session_state.get("wizard_controller")
    if isinstance(injected, WizardController):
        return injected
    return get_wizard_controller()


def _get_wizard_state() -> WizardState:
    state = st.session_state.get("wizard_state")
    if isinstance(state, WizardState):
        return state
    initial = WizardController.initial_state()
    st.session_state["wizard_state"] = initial
    return initial


def _render_result_summary(
    result: SearchResult,
    resolved_outcome: SearchOutcome | None,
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


def _poll_relaxation_into_state(controller: WizardController, state: WizardState) -> WizardState:
    if state.relaxation_status is not RelaxationStatus.RUNNING:
        return state
    polled = controller.poll_relaxation(state)
    if polled is not state:
        st.session_state["wizard_state"] = polled
    return polled


@st.fragment(run_every=0.5)
def _background_relaxation_poller() -> None:
    state = _get_wizard_state()
    if state.relaxation_status is not RelaxationStatus.RUNNING:
        return
    controller = _get_active_controller()
    polled = _poll_relaxation_into_state(controller, state)
    if polled is not state:
        st.rerun()


def run() -> None:
    """Render the OptiHome Streamlit workspace with adaptive guided wizard and persistent map."""
    st.set_page_config(page_title="OptiHome", layout="wide")
    st.title("OptiHome")

    state = _get_wizard_state()
    if state.relaxation_status is RelaxationStatus.RUNNING:
        state = _poll_relaxation_into_state(_get_active_controller(), state)

    wizard_col, map_col = st.columns([5, 7], gap="large")

    with wizard_col:
        action = render_wizard_card(state)
        if action.reset_clicked:
            _get_active_controller().cancel_relaxation(state)
            st.session_state["wizard_state"] = WizardController.initial_state()
            st.rerun()
        elif action.submitted_text is not None:
            controller = _get_active_controller()
            with st.spinner("Updating your search..."):
                try:
                    next_state = controller.handle_reply(state, action.submitted_text)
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
            render_ranked_results(state.last_result)

    with map_col:
        if state.last_result is not None:
            _render_result_summary(state.last_result, state.resolved_outcome)
            render_map(
                resolved_constraints=state.last_result.resolved_constraints,
                required_intersection_geojson=state.last_result.required_intersection_geojson,
                candidates=state.last_result.candidates,
            )
        else:
            render_map()


if __name__ == "__main__":
    run()
