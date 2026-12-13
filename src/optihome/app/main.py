"""Streamlit entrypoint for OptiHome's adaptive guided wizard and persistent map."""

from __future__ import annotations

import html
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, TypeGuard

import streamlit as st

from optihome.app.live_scan import LiveScanStatus
from optihome.app.runtime import OptiHomeRuntime
from optihome.app.wizard import WizardState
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
    clear_manual_editor_state,
    render_active_constraints,
    render_ranked_results,
    render_wizard_card,
)


@dataclass(frozen=True, slots=True)
class _OutcomeDisplay:
    """Display metadata for the map result summary status badge."""

    label: str
    detail: str
    accent_color: str
    background_color: str
    border_color: str


_OUTCOME_DISPLAY: dict[SearchOutcome, _OutcomeDisplay] = {
    SearchOutcome.TOO_FEW: _OutcomeDisplay(
        label="후보 부족",
        detail=f"{MIN_CANDIDATES}곳 미만",
        accent_color="#ef4444",
        background_color="rgba(239, 68, 68, 0.10)",
        border_color="rgba(239, 68, 68, 0.35)",
    ),
    SearchOutcome.TARGET_REACHED: _OutcomeDisplay(
        label="적정 범위",
        detail=f"{MIN_CANDIDATES}–{MAX_CANDIDATES}곳 또는 조건 입력 완료",
        accent_color="#16a34a",
        background_color="rgba(34, 197, 94, 0.10)",
        border_color="rgba(34, 197, 94, 0.35)",
    ),
    SearchOutcome.TOO_MANY: _OutcomeDisplay(
        label="후보 과다",
        detail=f"{MAX_CANDIDATES}곳 초과",
        accent_color="#d97706",
        background_color="rgba(245, 158, 11, 0.10)",
        border_color="rgba(245, 158, 11, 0.35)",
    ),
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


_SESSION_QUERY_PARAM = "session"


def _read_session_query_param() -> str | None:
    raw = st.query_params.get(_SESSION_QUERY_PARAM)
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    return cleaned or None


def _write_session_query_param(session_id: str) -> None:
    if st.query_params.get(_SESSION_QUERY_PARAM) != session_id:
        st.query_params[_SESSION_QUERY_PARAM] = session_id


def _bind_session(session_id: str, state: WizardState) -> tuple[str, WizardState]:
    st.session_state["session_id"] = session_id
    st.session_state["wizard_state"] = state
    st.session_state.pop("last_map_click_sig", None)
    st.session_state.pop("_ranked_results_synced_sort_criterion", None)
    st.session_state.pop("ranked_results_sort_criterion", None)
    clear_manual_editor_state()
    _write_session_query_param(session_id)
    return session_id, state


def _is_wizard_state(value: object) -> TypeGuard[WizardState]:
    """Recognize ``WizardState`` even across Streamlit module hot-reloads."""
    return isinstance(value, WizardState) or (
        type(value).__name__ == "WizardState"
        and hasattr(value, "run_id")
        and hasattr(value, "live_scan_status")
    )


def _get_active_session(runtime: OptiHomeRuntime) -> tuple[str, WizardState]:
    url_session_id = _read_session_query_param()
    active_session_id = st.session_state.get("session_id")
    active_state = st.session_state.get("wizard_state")

    if (
        isinstance(active_session_id, str)
        and active_session_id
        and _is_wizard_state(active_state)
        and url_session_id == active_session_id
    ):
        return active_session_id, active_state

    session = runtime.open_session(url_session_id)
    return _bind_session(session.session_id, session.state)


def _commit_wizard_state(
    runtime: OptiHomeRuntime,
    session_id: str,
    next_state: WizardState,
) -> WizardState:
    st.session_state["wizard_state"] = next_state
    runtime.save_session(session_id, next_state)
    return next_state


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
    session_id: str,
    state: WizardState,
    selected_key: CandidateKey | None,
    *,
    source: CandidateSelectionSource | None = None,
) -> None:
    next_state = runtime.select_candidate(
        state,
        selected_key,
        source=source,
    )
    should_fetch, force_refresh = runtime.needs_on_demand_live_fetch(next_state)
    if should_fetch:
        with st.spinner("실시간 매물을 확인하고 있어요..."):
            next_state = runtime.fetch_live_listings(
                next_state,
                force_refresh=force_refresh,
            )
    _commit_wizard_state(runtime, session_id, next_state)
    st.rerun()


def _build_result_summary_html(
    result: SearchResult,
    display_outcome: SearchOutcome,
) -> str:
    """Build a responsive, non-truncating HTML summary strip for search results."""
    outcome = _OUTCOME_DISPLAY[display_outcome]
    candidate_count = html.escape(f"{len(result.candidates):,}곳")
    tx_count = html.escape(f"{result.total_matching_transactions:,}건")
    status_label = html.escape(outcome.label)
    status_detail = html.escape(outcome.detail)

    card_style = (
        "flex: 0 1 auto; "
        "padding: 0.55rem 0.85rem; "
        "border-radius: 0.5rem; "
        "border: 1px solid rgba(128, 128, 128, 0.25); "
        "background: var(--secondary-background-color, rgba(128, 128, 128, 0.08));"
    )
    label_style = "font-size: 0.78rem; opacity: 0.75; line-height: 1.3; margin-bottom: 0.2rem;"
    value_style = "font-size: 1.25rem; font-weight: 700; line-height: 1.3; white-space: nowrap;"
    status_card_style = (
        "flex: 1 1 13rem; "
        "padding: 0.55rem 0.85rem; "
        "border-radius: 0.5rem; "
        f"border: 1px solid {outcome.border_color}; "
        f"background: {outcome.background_color};"
    )

    return (
        '<div class="optihome-result-summary" '
        'style="display: flex; flex-wrap: wrap; align-items: stretch; gap: 0.625rem;">'
        f'<div style="{card_style}">'
        f'<div style="{label_style}">후보 단지</div>'
        f'<div style="{value_style}">{candidate_count}</div>'
        "</div>"
        f'<div style="{card_style}">'
        f'<div style="{label_style}">일치하는 실거래</div>'
        f'<div style="{value_style}">{tx_count}</div>'
        "</div>"
        f'<div style="{status_card_style}">'
        f'<div style="{label_style}">검색 상태</div>'
        '<div style="display: flex; flex-wrap: wrap; align-items: baseline; '
        'gap: 0.25rem 0.5rem; line-height: 1.35;">'
        f'<span style="font-size: 0.95rem; font-weight: 700; '
        f'color: {outcome.accent_color}; white-space: nowrap;">{status_label}</span>'
        f'<span style="font-size: 0.82rem; opacity: 0.85; '
        f'overflow-wrap: anywhere;">{status_detail}</span>'
        "</div>"
        "</div>"
        "</div>"
    )


def _render_result_summary(
    result: SearchResult,
    resolved_outcome: SearchOutcome | None,
    *,
    max_map_markers: int | None = DEFAULT_MAX_MAP_MARKERS,
) -> None:
    display_outcome = resolved_outcome or result.outcome
    st.html(_build_result_summary_html(result, display_outcome))

    if result.required_intersection_geojson is None:
        st.info("필수 통근 권역이 서로 겹치지 않아 검색된 후보가 없어요.")
    elif (
        result.live_verification is not None
        and display_outcome is SearchOutcome.TOO_FEW
        and len(result.live_verification.verified) < MIN_CANDIDATES
    ):
        lv = result.live_verification
        st.info(
            f"상위 {lv.scanned_count}곳의 실시간 매물을 확인했으나 "
            f"조건에 맞는 매물이 있는 단지가 {len(lv.verified)}곳({MIN_CANDIDATES}곳 미만)뿐이에요."
        )

    parts = [rc.summary_label for rc in result.resolved_constraints]
    if parts:
        st.caption(" | ".join(parts))

    if max_map_markers is not None and len(result.candidates) > max_map_markers:
        st.caption(
            f"전체 {len(result.candidates):,}곳 중 상위 {max_map_markers:,}곳만 지도에 표시돼요 "
            "— 마법사에서 조건을 더 좁히면 모든 핀을 확인할 수 있어요."
        )


def _poll_relaxation_into_state(
    runtime: OptiHomeRuntime,
    session_id: str,
    state: WizardState,
) -> WizardState:
    if state.relaxation_status != RelaxationStatus.RUNNING:
        return state
    polled = runtime.poll_relaxation(state)
    if polled is not state:
        _commit_wizard_state(runtime, session_id, polled)
    return polled


@st.fragment(run_every=0.5)
def _background_relaxation_poller() -> None:
    runtime = _get_active_runtime()
    session_id, state = _get_active_session(runtime)
    if state.relaxation_status != RelaxationStatus.RUNNING:
        return
    polled = _poll_relaxation_into_state(runtime, session_id, state)
    if polled is not state:
        st.rerun()


def _poll_live_scan_into_state(
    runtime: OptiHomeRuntime,
    session_id: str,
    state: WizardState,
) -> WizardState:
    if state.live_scan_status != LiveScanStatus.RUNNING:
        return state
    polled = runtime.poll_live_scan(state)
    if polled is not state:
        _commit_wizard_state(runtime, session_id, polled)
    return polled


@st.fragment(run_every=0.5)
def _background_live_scan_poller() -> None:
    runtime = _get_active_runtime()
    session_id, state = _get_active_session(runtime)
    if state.live_scan_status != LiveScanStatus.RUNNING:
        return
    polled = _poll_live_scan_into_state(runtime, session_id, state)
    if polled is not state:
        st.rerun()


def run() -> None:
    """Render the OptiHome Streamlit workspace with adaptive guided wizard and persistent map."""
    st.set_page_config(page_title="OptiHome", layout="wide")
    st.title("OptiHome")

    runtime = _get_active_runtime()
    session_id, state = _get_active_session(runtime)
    if state.live_scan_status == LiveScanStatus.RUNNING:
        state = _poll_live_scan_into_state(runtime, session_id, state)
    if state.relaxation_status == RelaxationStatus.RUNNING:
        state = _poll_relaxation_into_state(runtime, session_id, state)

    wizard_col, map_col = st.columns([5, 7], gap="large")

    with wizard_col:
        action = render_wizard_card(state)
        if action.reset_clicked:
            fresh = runtime.start_new_session(state, previous_session_id=session_id)
            _bind_session(fresh.session_id, fresh.state)
            st.rerun()
        elif action.submitted_text is not None:
            with st.spinner("검색 조건을 업데이트하고 있어요..."):
                next_state = runtime.submit_reply(state, action.submitted_text)
                _commit_wizard_state(runtime, session_id, next_state)
            st.rerun()

        if state.live_scan_status == LiveScanStatus.RUNNING:
            _background_live_scan_poller()
        if state.relaxation_status == RelaxationStatus.RUNNING:
            _background_relaxation_poller()

        manual_action = render_active_constraints(
            state.criteria,
            locked_relaxations=state.locked_relaxations,
        )
        if manual_action.applied_criteria is not None:
            with st.spinner("검색 조건을 적용하고 있어요..."):
                next_state = runtime.apply_manual_criteria(
                    state,
                    manual_action.applied_criteria,
                )
                _commit_wizard_state(runtime, session_id, next_state)
            st.rerun()

        if state.last_result is not None and state.last_result.candidates:
            results_action = render_ranked_results(
                state.last_result,
                sort_criterion=state.criteria.sort_criterion,
                commute_constraints=state.criteria.commute_constraints,
                selected_candidate_key=state.selected_candidate_key,
                live_scan_in_progress=state.live_scan_status == LiveScanStatus.RUNNING,
            )
            if results_action.selected_sort_criterion is not None:
                with st.spinner("정렬 기준을 적용하고 있어요..."):
                    next_state = runtime.set_sort_criterion(
                        state,
                        results_action.selected_sort_criterion,
                    )
                    _commit_wizard_state(runtime, session_id, next_state)
                st.rerun()
            elif results_action.verify_more_clicked:
                with st.spinner("추가 단지의 실시간 매물을 확인하고 있어요..."):
                    next_state = runtime.verify_more_candidates(state)
                    _commit_wizard_state(runtime, session_id, next_state)
                st.rerun()
            elif results_action.selected_candidate_key is not None:
                _select_candidate_and_rerun(
                    runtime,
                    session_id,
                    state,
                    results_action.selected_candidate_key,
                    source=CandidateSelectionSource.RANKED_LIST,
                )

    with map_col:
        if state.last_result is not None:
            _render_result_summary(state.last_result, state.resolved_outcome)
            rendered_selected_key = state.selected_candidate_key
            map_state = render_map(
                resolved_constraints=state.last_result.resolved_constraints,
                required_intersection_geojson=state.last_result.required_intersection_geojson,
                preferred_overlap_geojson=state.last_result.preferred_overlap_geojson,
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
                        runtime,
                        session_id,
                        state,
                        next_key,
                        source=CandidateSelectionSource.MAP_PIN,
                    )

            if rendered_selected_key is not None:
                inspection = runtime.inspect_candidate(state)
                if inspection is None:
                    _select_candidate_and_rerun(runtime, session_id, state, None)
                else:
                    inspection_action = render_candidate_inspection_card(
                        inspection,
                        neighborhood_assessment=state.neighborhood_assessment,
                        live_listings=state.live_listings,
                    )
                    if inspection_action.close_clicked:
                        _select_candidate_and_rerun(runtime, session_id, state, None)
                    elif inspection_action.assess_neighborhood_clicked:
                        with st.spinner("주변 환경 분석을 생성하고 있어요..."):
                            _commit_wizard_state(
                                runtime,
                                session_id,
                                runtime.assess_neighborhood(state),
                            )
                        st.rerun()
                    elif (
                        inspection_action.fetch_live_listings_clicked
                        or inspection_action.refresh_live_listings_clicked
                    ):
                        force_refresh = inspection_action.refresh_live_listings_clicked
                        spinner_text = (
                            "실시간 매물을 새로고침하고 있어요..."
                            if force_refresh
                            else "실시간 매물을 확인하고 있어요..."
                        )
                        with st.spinner(spinner_text):
                            _commit_wizard_state(
                                runtime,
                                session_id,
                                runtime.fetch_live_listings(
                                    state,
                                    force_refresh=force_refresh,
                                ),
                            )
                        st.rerun()
        else:
            render_map()


if __name__ == "__main__":
    run()
