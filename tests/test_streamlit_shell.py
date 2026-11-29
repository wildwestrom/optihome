"""Tests for the OptiHome Streamlit adaptive guided wizard UI (optihome.app.main)."""

from __future__ import annotations

import ast
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from housing import HousingDB
from streamlit.testing.v1 import AppTest
from traveltime import client as traveltime_client

from optihome.app.runtime import OptiHomeRuntime
from optihome.app.wizard import WizardController
from optihome.domain import (
    Candidate,
    CandidateKey,
    CommuteConstraint,
    ConstraintUpdate,
    Deal,
    GeocodedLocation,
    GeoPoint,
    HousingType,
    NeighborhoodAssessment,
    Precision,
    Priority,
    QuestionTopic,
    RelaxationAction,
    RelaxationAttempt,
    RelaxationDecision,
    RelaxationFeedback,
    RelaxationMode,
    RelaxationStatus,
    ResolvedCommuteConstraint,
    SearchCriteria,
    SearchOutcome,
    SearchResult,
    Transaction,
    TransportMode,
    candidate_key,
    classify_outcome,
)
from optihome.ports import NeighborhoodAssessmentError, NeighborhoodAssessor
from optihome.ui import map as map_ui
from optihome.ui.inspection import make_on_demand_neighborhood_panel
from optihome.ui.map import DEFAULT_MAX_MAP_MARKERS, candidate_marker_tooltip

APP_PATH = Path(__file__).resolve().parents[1] / "src" / "optihome" / "app" / "main.py"

_ISO: dict[str, object] = {
    "type": "Polygon",
    "coordinates": [
        [[127.0, 37.49], [127.06, 37.49], [127.06, 37.52], [127.0, 37.52], [127.0, 37.49]]
    ],
}


class _StubSearchService:
    def __init__(
        self,
        count: int | Sequence[int],
        *,
        precision: Precision = Precision.JIBUN,
    ) -> None:
        self._counts = [count] if isinstance(count, int) else list(count)
        self._precision = precision

    def search(self, criteria: SearchCriteria) -> SearchResult:
        current_count = self._counts.pop(0) if len(self._counts) > 1 else self._counts[0]
        resolved = tuple(
            ResolvedCommuteConstraint(
                constraint=c,
                destination=GeocodedLocation(
                    query=c.destination_query,
                    lat=37.5000263,
                    lon=127.0365456,
                    road_address="서울특별시 강남구 테헤란로 152",
                ),
                isochrone_geojson=dict(_ISO),
            )
            for c in criteria.commute_constraints
        )
        cands = [
            Candidate(
                location_id=i,
                housing_type=HousingType.APARTMENT,
                deal=Deal.JEONSE,
                precision=self._precision,
                transaction_count=9,
                lat=37.50 + i * 0.001,
                lon=127.03,
                address=f"서울특별시 강남구 역삼동 {i}",
                building_name=f"테스트아파트 {i}",
                latest_amount_manwon=30_000,
                latest_floor_space=59.5,
                latest_contract_date="2026-10-15",
            )
            for i in range(1, current_count + 1)
        ]
        return SearchResult(
            resolved_constraints=resolved,
            required_intersection_geojson=dict(_ISO) if current_count > 0 else None,
            candidates=cands,
            outcome=classify_outcome(current_count),
            total_matching_transactions=sum(c.transaction_count for c in cands),
        )


class _StubLLM:
    def __init__(
        self,
        updates: Sequence[ConstraintUpdate],
        feedbacks: Sequence[RelaxationFeedback] = (),
    ) -> None:
        self._updates = list(updates)
        self._feedbacks = list(feedbacks)

    def parse_constraints(
        self,
        user_text: str,
        *,
        current_criteria: SearchCriteria,
        current_topic: QuestionTopic | None,
    ) -> ConstraintUpdate:
        return self._updates.pop(0) if len(self._updates) > 1 else self._updates[0]

    def parse_relaxation_reply(
        self,
        user_text: str,
        *,
        current_criteria: SearchCriteria,
        pending_relaxation: RelaxationAttempt | None,
        locked_actions: frozenset[RelaxationAction],
    ) -> RelaxationFeedback:
        if not self._feedbacks:
            return RelaxationFeedback()
        return self._feedbacks.pop(0) if len(self._feedbacks) > 1 else self._feedbacks[0]

    def generate_prompt(
        self,
        *,
        topic: QuestionTopic | None,
        outcome: SearchOutcome | None,
        criteria: SearchCriteria,
        candidate_count: int | None,
        last_user_text: str | None = None,
        relaxation: RelaxationAttempt | None = None,
    ) -> str:
        if relaxation is not None:
            return (
                f"Background easing found +{relaxation.additional_candidates} candidates "
                f"(now {candidate_count}). Accept or revert?"
            )
        if topic is not None:
            return f"Next step prompt for {topic.value}"
        if outcome is SearchOutcome.TOO_FEW:
            return f"Results are sparse ({candidate_count}). What can you compromise on?"
        return f"Results ready ({candidate_count} candidates)"


class _StubClassifier:
    def choose_next_topic(
        self,
        *,
        available_topics: Sequence[QuestionTopic],
        criteria: SearchCriteria,
        candidate_count: int,
        last_user_text: str | None = None,
    ) -> QuestionTopic:
        return available_topics[0]

    def choose_relaxation(
        self,
        *,
        available_actions: Sequence[RelaxationAction],
        criteria: SearchCriteria,
        candidate_count: int,
        last_user_text: str | None = None,
    ) -> RelaxationDecision:
        return RelaxationDecision(
            action=available_actions[0],
            mode=RelaxationMode.AUTO_APPLY,
        )


def test_workspace_exposes_data_layer_clients() -> None:
    assert HousingDB is not None
    assert callable(traveltime_client)


def test_streamlit_shell_boots_with_guided_wizard_card_and_no_chat_log() -> None:
    at = AppTest.from_file(str(APP_PATH))
    at.run(timeout=15)

    assert not at.exception
    assert len(at.title) == 1
    assert "OptiHome" in at.title[0].value
    assert len(at.text_area) == 1
    assert len(at.chat_message) == 0


def test_guided_wizard_updates_constraints_map_and_ranked_results_live() -> None:
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    controller = WizardController(
        search_service=_StubSearchService(count=15),
        llm=_StubLLM(
            [
                ConstraintUpdate(
                    commute_constraints=(work,),
                    budget_max_deposit=50_000,
                    deals=(Deal.JEONSE,),
                    housing_types=(HousingType.APARTMENT,),
                    min_floor_space=59.0,
                ),
                ConstraintUpdate(),  # Exhaust EXTRA_COMMUTE -> TARGET_REACHED
            ]
        ),
        classifier=_StubClassifier(),
    )

    at = AppTest.from_file(str(APP_PATH))
    at.session_state["wizard_controller"] = controller
    at.run(timeout=15)
    assert not at.exception

    # Turn 1: multi-constraint open-ended reply
    at.text_area[0].input("Work at 테헤란로 152 within 30m, jeonse apartment under 5억, 59m²")
    at.button[0].click().run(timeout=15)

    assert not at.exception
    assert any(m.label == "Candidates" and m.value == "15" for m in at.metric)
    assert any("Next step prompt for extra_commute" in md.value for md in at.markdown)
    assert any("50,000만원" in md.value for md in at.markdown)

    # Turn 2: exhaust last topic -> resolveOutcome transitions TOO_MANY -> TARGET_REACHED
    at.text_area[0].input("No other destinations")
    at.button[0].click().run(timeout=15)

    assert not at.exception
    state = at.session_state["wizard_state"]
    assert state.resolved_outcome is SearchOutcome.TARGET_REACHED
    assert len(state.last_result.candidates) == 15
    assert any("테스트아파트 1" in md.value for md in at.markdown)
    assert any("all 15 shown on map" in c.value for c in at.caption)


def test_streamlit_sparse_results_runs_background_relaxation_and_reports_update() -> None:
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=10,
        priority=Priority.REQUIRED,
    )
    controller = WizardController(
        search_service=_StubSearchService([1, 6]),
        llm=_StubLLM(
            updates=[ConstraintUpdate(commute_constraints=(work,), budget_max_deposit=30_000)],
            feedbacks=[RelaxationFeedback(accept_relaxed=True)],
        ),
        classifier=_StubClassifier(),
    )

    at = AppTest.from_file(str(APP_PATH))
    at.session_state["wizard_controller"] = controller
    at.run(timeout=15)

    at.text_area[0].input("Work at 테헤란로 152 within 10m, deposit 3억")
    at.button[0].click().run(timeout=15)
    assert not at.exception

    # Give background thread a brief moment to complete, then rerun so poll_relaxation folds it in
    deadline = time.monotonic() + 3.0
    while (
        at.session_state["wizard_state"].relaxation_status is RelaxationStatus.RUNNING
        and time.monotonic() < deadline
    ):
        time.sleep(0.02)
        at.run(timeout=15)

    assert not at.exception
    state = at.session_state["wizard_state"]
    assert state.relaxation_status is RelaxationStatus.READY
    assert state.pending_relaxation is not None
    assert any(m.label == "Candidates" and m.value == "6" for m in at.metric)
    assert any("+5" in md.value for md in at.markdown)

    # User accepts eased constraints -> transitions to TARGET_REACHED
    at.text_area[0].input("Accept the eased commute time")
    at.button[0].click().run(timeout=15)
    assert not at.exception
    final_state = at.session_state["wizard_state"]
    assert final_state.resolved_outcome is SearchOutcome.TARGET_REACHED
    assert final_state.pending_relaxation is None


class _StubNeighborhoodAssessor:
    def assess(
        self,
        candidate: Candidate,
        *,
        criteria: SearchCriteria,
    ) -> NeighborhoodAssessment:
        return NeighborhoodAssessment(
            summary=f"Quiet residential pocket near {candidate.address}.",
            highlights=("Walkable subway access",),
            concerns=("Limited street parking",),
        )


def test_clicking_candidate_pin_displays_user_driven_inspection_card_and_precision_caveat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    controller = WizardController(
        search_service=_StubSearchService(count=15, precision=Precision.DONG),
        llm=_StubLLM(
            [
                ConstraintUpdate(
                    commute_constraints=(work,),
                    budget_max_deposit=40_000,
                )
            ]
        ),
        classifier=_StubClassifier(),
    )

    click_payload: dict[str, Any] = {}
    monkeypatch.setattr(
        "optihome.ui.map.st_folium",
        lambda *_args, **_kwargs: dict(click_payload),
    )

    at = AppTest.from_file(str(APP_PATH))
    at.session_state["wizard_controller"] = controller
    at.run(timeout=15)

    at.text_area[0].input("Work at 테헤란로 152 within 30m, deposit under 4억")
    at.button[0].click().run(timeout=15)
    assert not at.exception

    selected = at.session_state["wizard_state"].last_result.candidates[0]
    click_payload["last_object_clicked_tooltip"] = candidate_marker_tooltip(selected)
    click_payload["last_object_clicked"] = {"lat": selected.lat, "lng": selected.lon}
    click_payload["last_object_clicked_count"] = 1
    at.run(timeout=15)

    assert not at.exception
    assert any(selected.building_name in sh.value for sh in at.subheader)
    assert any("30,000만원" in md.value for md in at.markdown)
    assert any("dong" in info.value for info in at.info)
    # Unrequested attributes (floor space, transaction count) must not appear in the inspection card
    assert not any("59.5 m²" in md.value for md in at.markdown)
    assert not any("Transactions" in md.value for md in at.markdown)

    # Closing the card clears selection and does not immediately reopen on the same click payload
    close_btn = next(b for b in at.button if b.label == "Close")
    close_btn.click().run(timeout=15)
    assert not at.exception
    assert not any(selected.building_name in sh.value for sh in at.subheader)

    # Re-clicking the same pin increments last_object_clicked_count and re-opens the card
    click_payload["last_object_clicked_count"] = 2
    at.run(timeout=15)
    assert not at.exception
    assert any(selected.building_name in sh.value for sh in at.subheader)


def test_inspection_card_renders_pluggable_neighborhood_assessment_seam(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assessor: NeighborhoodAssessor = _StubNeighborhoodAssessor()
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    controller = WizardController(
        search_service=_StubSearchService(count=4, precision=Precision.JIBUN),
        llm=_StubLLM([ConstraintUpdate(commute_constraints=(work,))]),
        classifier=_StubClassifier(),
    )

    click_payload: dict[str, Any] = {}
    monkeypatch.setattr(
        "optihome.ui.map.st_folium",
        lambda *_args, **_kwargs: dict(click_payload),
    )

    at = AppTest.from_file(str(APP_PATH))
    at.session_state["wizard_controller"] = controller
    at.session_state["neighborhood_assessor"] = assessor
    at.run(timeout=15)

    at.text_area[0].input("Work at 테헤란로 152 within 30m")
    at.button[0].click().run(timeout=15)

    selected = at.session_state["wizard_state"].last_result.candidates[0]
    click_payload["last_object_clicked_tooltip"] = candidate_marker_tooltip(selected)
    click_payload["last_object_clicked"] = {"lat": selected.lat, "lng": selected.lon}
    at.run(timeout=15)

    assert not at.exception
    assert any("Quiet residential pocket" in md.value for md in at.markdown)
    assert any("Walkable subway access" in md.value for md in at.markdown)
    assert any("Limited street parking" in md.value for md in at.markdown)


class _CountingNeighborhoodAssessor:
    def __init__(self, *, error: Exception | None = None) -> None:
        self.calls: list[int] = []
        self._error = error

    def assess(
        self,
        candidate: Candidate,
        *,
        criteria: SearchCriteria,
    ) -> NeighborhoodAssessment:
        self.calls.append(candidate.location_id)
        if self._error is not None:
            raise self._error
        return NeighborhoodAssessment(
            summary=f"On-demand report for {candidate.address}.",
            highlights=("Close to Line 2 subway",),
            concerns=("Busy main avenue nearby",),
        )


def test_on_demand_neighborhood_panel_keeps_pin_click_instant_and_caches_in_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assessor = _CountingNeighborhoodAssessor()
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    controller = WizardController(
        search_service=_StubSearchService(count=4, precision=Precision.JIBUN),
        llm=_StubLLM([ConstraintUpdate(commute_constraints=(work,))]),
        classifier=_StubClassifier(),
    )

    click_payload: dict[str, Any] = {}
    monkeypatch.setattr(
        "optihome.ui.map.st_folium",
        lambda *_args, **_kwargs: dict(click_payload),
    )

    at = AppTest.from_file(str(APP_PATH))
    at.session_state["wizard_controller"] = controller
    at.session_state["neighborhood_panel"] = make_on_demand_neighborhood_panel(assessor)
    at.run(timeout=15)

    at.text_area[0].input("Work at 테헤란로 152 within 30m")
    at.button[0].click().run(timeout=15)

    selected = at.session_state["wizard_state"].last_result.candidates[0]
    click_payload["last_object_clicked_tooltip"] = candidate_marker_tooltip(selected)
    click_payload["last_object_clicked"] = {"lat": selected.lat, "lng": selected.lon}
    at.run(timeout=15)

    # Pin selection is instant: assessor has not been called yet, button is shown
    assert not at.exception
    assert assessor.calls == []
    gen_btn = next(b for b in at.button if b.label == "Generate neighborhood assessment")

    # Clicking the button fetches once and displays the assessment
    gen_btn.click().run(timeout=15)
    assert not at.exception
    assert assessor.calls == [selected.location_id]
    assert any("On-demand report for" in md.value for md in at.markdown)
    assert any("Close to Line 2 subway" in md.value for md in at.markdown)
    assert any("Busy main avenue nearby" in md.value for md in at.markdown)

    # Subsequent reruns serve from session_state cache without calling assessor again
    at.run(timeout=15)
    assert not at.exception
    assert assessor.calls == [selected.location_id]
    assert any("On-demand report for" in md.value for md in at.markdown)


def test_on_demand_neighborhood_panel_degrades_gracefully_on_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failing_assessor = _CountingNeighborhoodAssessor(
        error=NeighborhoodAssessmentError("Gemini temporarily unavailable")
    )
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    controller = WizardController(
        search_service=_StubSearchService(count=4, precision=Precision.JIBUN),
        llm=_StubLLM([ConstraintUpdate(commute_constraints=(work,))]),
        classifier=_StubClassifier(),
    )

    click_payload: dict[str, Any] = {}
    monkeypatch.setattr(
        "optihome.ui.map.st_folium",
        lambda *_args, **_kwargs: dict(click_payload),
    )

    at = AppTest.from_file(str(APP_PATH))
    at.session_state["wizard_controller"] = controller
    at.session_state["neighborhood_panel"] = make_on_demand_neighborhood_panel(failing_assessor)
    at.run(timeout=15)

    at.text_area[0].input("Work at 테헤란로 152 within 30m")
    at.button[0].click().run(timeout=15)

    selected = at.session_state["wizard_state"].last_result.candidates[0]
    click_payload["last_object_clicked_tooltip"] = candidate_marker_tooltip(selected)
    click_payload["last_object_clicked"] = {"lat": selected.lat, "lng": selected.lon}
    at.run(timeout=15)

    gen_btn = next(b for b in at.button if b.label == "Generate neighborhood assessment")
    gen_btn.click().run(timeout=15)

    assert not at.exception
    assert len(failing_assessor.calls) == 1
    assert any("Gemini temporarily unavailable" in w.value for w in at.warning)


def test_capped_map_notice_renders_only_when_candidates_exceed_map_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    monkeypatch.setattr("optihome.ui.map.st_folium", lambda *_args, **_kwargs: {})

    # Case 1: within map cap (15 <= DEFAULT_MAX_MAP_MARKERS) -> no capped-map notice
    small_controller = WizardController(
        search_service=_StubSearchService(count=15),
        llm=_StubLLM([ConstraintUpdate(commute_constraints=(work,))]),
        classifier=_StubClassifier(),
    )
    at_small = AppTest.from_file(str(APP_PATH))
    at_small.session_state["wizard_controller"] = small_controller
    at_small.run(timeout=15)
    at_small.text_area[0].input("Work at 테헤란로 152 within 30m")
    at_small.button[0].click().run(timeout=15)

    assert not at_small.exception
    assert not any("candidates on the map" in c.value for c in at_small.caption)

    # Case 2: exceeds map cap -> capped-map notice renders and ranked caption is honest
    total = DEFAULT_MAX_MAP_MARKERS + 50
    large_controller = WizardController(
        search_service=_StubSearchService(count=total),
        llm=_StubLLM(
            [
                ConstraintUpdate(
                    commute_constraints=(work,),
                    budget_max_deposit=50_000,
                    deals=(Deal.JEONSE,),
                    housing_types=(HousingType.APARTMENT,),
                    min_floor_space=59.0,
                ),
                ConstraintUpdate(),  # Exhaust EXTRA_COMMUTE -> TARGET_REACHED with > cap candidates
            ]
        ),
        classifier=_StubClassifier(),
    )
    at_large = AppTest.from_file(str(APP_PATH))
    at_large.session_state["wizard_controller"] = large_controller
    at_large.run(timeout=15)

    at_large.text_area[0].input("Work at 테헤란로 152 within 30m, jeonse apartment under 5억, 59m²")
    at_large.button[0].click().run(timeout=15)

    assert not at_large.exception
    assert any(m.label == "Candidates" and m.value == f"{total:,}" for m in at_large.metric)
    expected_notice = (
        f"Showing top {DEFAULT_MAX_MAP_MARKERS:,} of {total:,} candidates on the map"
    )
    assert any(expected_notice in c.value for c in at_large.caption)

    # Turn 2: exhaust last topic -> TARGET_REACHED with > cap candidates
    at_large.text_area[0].input("No other destinations")
    at_large.button[0].click().run(timeout=15)

    assert not at_large.exception
    assert any(f"top {DEFAULT_MAX_MAP_MARKERS:,} shown on map" in c.value for c in at_large.caption)
    assert not any(f"all {total:,} shown on map" in c.value for c in at_large.caption)


def test_ranked_candidate_inspect_button_opens_card_syncs_map_and_close_restores_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assessor = _StubNeighborhoodAssessor()
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    controller = WizardController(
        search_service=_StubSearchService(count=5),
        llm=_StubLLM(
            [
                ConstraintUpdate(
                    commute_constraints=(work,),
                    budget_max_deposit=50_000,
                    deals=(Deal.JEONSE,),
                    housing_types=(HousingType.APARTMENT,),
                    min_floor_space=59.0,
                ),
            ]
        ),
        classifier=_StubClassifier(),
    )

    seen_selected_keys: list[CandidateKey | None] = []
    real_render_map = map_ui.render_map

    def _spy_render_map(*args: Any, **kwargs: Any) -> dict[str, Any]:
        seen_selected_keys.append(kwargs.get("selected_candidate_key"))
        return real_render_map(*args, **kwargs)

    monkeypatch.setattr("optihome.ui.map.st_folium", lambda *_args, **_kwargs: {})
    monkeypatch.setattr("optihome.ui.map.render_map", _spy_render_map)

    at = AppTest.from_file(str(APP_PATH))
    at.session_state["wizard_controller"] = controller
    at.session_state["neighborhood_assessor"] = assessor
    at.run(timeout=15)

    at.text_area[0].input("Work at 테헤란로 152 within 30m, jeonse apartment under 5억, 59m²")
    at.button[0].click().run(timeout=15)
    assert not at.exception

    state = at.session_state["wizard_state"]
    assert state.resolved_outcome is SearchOutcome.TARGET_REACHED
    target = state.last_result.candidates[1]
    target_key = candidate_key(target)
    btn_key = f"inspect_ranked_{target.location_id}_{target.housing_type.value}_{target.deal.value}"

    inspect_btn = next(b for b in at.button if b.key == btn_key)
    assert inspect_btn.label == "Inspect"
    assert not inspect_btn.disabled

    seen_selected_keys.clear()
    inspect_btn.click().run(timeout=15)
    assert not at.exception

    # Selected key is stored, passed to render_map, inspection card + Feature 4 panel render
    assert at.session_state["selected_candidate_key"] == target_key
    assert seen_selected_keys[-1] == target_key
    assert any(target.building_name in sh.value for sh in at.subheader)
    assert any(f"Quiet residential pocket near {target.address}." in md.value for md in at.markdown)

    # Ranked list reflects the selected state with a disabled "Inspecting" button
    selected_btn = next(b for b in at.button if b.key == btn_key)
    assert selected_btn.label == "Inspecting"
    assert selected_btn.disabled

    # Closing the inspection card clears selection, updates render_map, and restores "Inspect"
    seen_selected_keys.clear()
    close_btn = next(b for b in at.button if b.label == "Close")
    close_btn.click().run(timeout=15)
    assert not at.exception

    assert "selected_candidate_key" not in at.session_state
    assert seen_selected_keys[-1] is None
    assert not any(target.building_name in sh.value for sh in at.subheader)
    restored_btn = next(b for b in at.button if b.key == btn_key)
    assert restored_btn.label == "Inspect"
    assert not restored_btn.disabled


def test_map_pin_click_immediately_syncs_render_map_highlight_without_looping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    controller = WizardController(
        search_service=_StubSearchService(count=5),
        llm=_StubLLM(
            [
                ConstraintUpdate(
                    commute_constraints=(work,),
                    budget_max_deposit=50_000,
                    deals=(Deal.JEONSE,),
                    housing_types=(HousingType.APARTMENT,),
                    min_floor_space=59.0,
                ),
            ]
        ),
        classifier=_StubClassifier(),
    )

    click_payload: dict[str, Any] = {}
    seen_selected_keys: list[CandidateKey | None] = []
    real_render_map = map_ui.render_map

    def _spy_render_map(*args: Any, **kwargs: Any) -> dict[str, Any]:
        seen_selected_keys.append(kwargs.get("selected_candidate_key"))
        return real_render_map(*args, **kwargs)

    monkeypatch.setattr(
        "optihome.ui.map.st_folium",
        lambda *_args, **_kwargs: dict(click_payload),
    )
    monkeypatch.setattr("optihome.ui.map.render_map", _spy_render_map)

    at = AppTest.from_file(str(APP_PATH))
    at.session_state["wizard_controller"] = controller
    at.run(timeout=15)

    at.text_area[0].input("Work at 테헤란로 152 within 30m, jeonse apartment under 5억, 59m²")
    at.button[0].click().run(timeout=15)
    assert not at.exception

    selected = at.session_state["wizard_state"].last_result.candidates[0]
    selected_key = candidate_key(selected)
    btn_key = (
        f"inspect_ranked_{selected.location_id}_"
        f"{selected.housing_type.value}_{selected.deal.value}"
    )

    seen_selected_keys.clear()
    click_payload["last_object_clicked_tooltip"] = candidate_marker_tooltip(selected)
    click_payload["last_object_clicked"] = {"lat": selected.lat, "lng": selected.lon}
    click_payload["last_object_clicked_count"] = 1
    at.run(timeout=15)

    assert not at.exception
    assert at.session_state["selected_candidate_key"] == selected_key
    # First render saw None, guarded rerun immediately passed selected_key, and stopped (no loop)
    assert seen_selected_keys == [None, selected_key]
    assert any(selected.building_name in sh.value for sh in at.subheader)
    ranked_btn = next(b for b in at.button if b.key == btn_key)
    assert ranked_btn.label == "Inspecting"
    assert ranked_btn.disabled

    # A subsequent rerun with the same click payload does not re-trigger another rerun
    seen_selected_keys.clear()
    at.run(timeout=15)
    assert not at.exception
    assert seen_selected_keys == [selected_key]


def test_streamlit_entrypoint_does_not_import_concrete_adapters() -> None:
    tree = ast.parse(APP_PATH.read_text(encoding="utf-8"))
    imported_modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported_modules.append(node.module)

    assert not any(
        mod == "optihome.adapters" or mod.startswith("optihome.adapters.")
        for mod in imported_modules
    )
    assert "optihome.app.runtime" in imported_modules


def test_streamlit_shell_delegates_to_runtime_and_rotates_run_id_on_start_over(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("optihome.ui.map.st_folium", lambda *_args, **_kwargs: {})

    class _LocalGeocoder:
        def geocode(self, query: str) -> GeocodedLocation | None:
            return GeocodedLocation(
                query=query,
                lat=37.5000263,
                lon=127.0365456,
                road_address="서울특별시 강남구 테헤란로 152",
            )

    class _LocalIsochroneProvider:
        def get_isochrone(
            self,
            point: GeoPoint,
            max_travel_minutes: int,
            transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT,
        ) -> dict[str, Any]:
            return dict(_ISO)

    class _LocalHousingRepo:
        def query_transactions_in_area(
            self,
            area_geojson: Mapping[str, Any],
            *,
            housing_types: Sequence[HousingType] | None = None,
            deals: Sequence[Deal] | None = None,
        ) -> list[Transaction]:
            return [
                Transaction(
                    housing_type=HousingType.APARTMENT,
                    deal=Deal.JEONSE,
                    amount_manwon=35_000,
                    monthly_rent_manwon=0,
                    floor_space=59.5,
                    location_id=i,
                    precision=Precision.JIBUN,
                    lat=37.50 + i * 0.001,
                    lon=127.03,
                    sigungu="서울특별시 강남구 역삼동",
                    jibun=f"{i}",
                    road=f"테헤란로 {i}",
                    building_name=f"런타임아파트 {i}",
                    contract_date="2026-10-15",
                )
                for i in range(1, 6)
            ]

    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    with OptiHomeRuntime(
        cache_path=tmp_path / "streamlit_runtime.sqlite",
        geocoder=_LocalGeocoder(),
        isochrone_provider=_LocalIsochroneProvider(),
        housing_repo=_LocalHousingRepo(),
        llm=_StubLLM(
            [
                ConstraintUpdate(
                    commute_constraints=(work,),
                    budget_max_deposit=50_000,
                    deals=(Deal.JEONSE,),
                    housing_types=(HousingType.APARTMENT,),
                    min_floor_space=59.0,
                )
            ]
        ),
        classifier=_StubClassifier(),
        neighborhood_assessor=_StubNeighborhoodAssessor(),
    ) as runtime:
        at = AppTest.from_file(str(APP_PATH))
        at.session_state["runtime"] = runtime
        at.run(timeout=15)

        assert not at.exception
        initial_state = at.session_state["wizard_state"]
        initial_run_id = initial_state.run_id
        assert initial_run_id

        at.text_area[0].input("Work at 테헤란로 152 within 30m, jeonse apartment under 5억, 59m²")
        at.button[0].click().run(timeout=15)

        assert not at.exception
        after_turn = at.session_state["wizard_state"]
        assert after_turn.run_id == initial_run_id
        assert after_turn.resolved_outcome is SearchOutcome.TARGET_REACHED
        assert any(m.label == "Candidates" and m.value == "5" for m in at.metric)

        start_over_btn = next(b for b in at.button if b.label == "Start over")
        start_over_btn.click().run(timeout=15)

        assert not at.exception
        reset_state = at.session_state["wizard_state"]
        assert reset_state.step_number == 1
        assert reset_state.last_result is None
        assert reset_state.run_id
        assert reset_state.run_id != initial_run_id
