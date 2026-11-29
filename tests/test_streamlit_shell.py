"""Tests for the OptiHome Streamlit adaptive guided wizard UI (optihome.app.main)."""

from __future__ import annotations

import time
from collections.abc import Sequence
from pathlib import Path

from housing import HousingDB
from streamlit.testing.v1 import AppTest
from traveltime import client as traveltime_client

from optihome.app.wizard import WizardController
from optihome.domain import (
    Candidate,
    CommuteConstraint,
    ConstraintUpdate,
    Deal,
    GeocodedLocation,
    HousingType,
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
    classify_outcome,
)

APP_PATH = Path(__file__).resolve().parents[1] / "src" / "optihome" / "app" / "main.py"

_ISO: dict[str, object] = {
    "type": "Polygon",
    "coordinates": [
        [[127.0, 37.49], [127.06, 37.49], [127.06, 37.52], [127.0, 37.52], [127.0, 37.49]]
    ],
}


class _StubSearchService:
    def __init__(self, count: int | Sequence[int]) -> None:
        self._counts = [count] if isinstance(count, int) else list(count)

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
                precision=Precision.JIBUN,
                transaction_count=1,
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
            total_matching_transactions=current_count,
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
