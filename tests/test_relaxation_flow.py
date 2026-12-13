"""Tests for concurrent background constraint relaxation (tooFew flow)."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Sequence

from optihome.app.wizard import WizardController, WizardState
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
from optihome.ports import ClassificationError

_ISO: dict[str, object] = {
    "type": "Polygon",
    "coordinates": [
        [[127.0, 37.49], [127.06, 37.49], [127.06, 37.52], [127.0, 37.52], [127.0, 37.49]]
    ],
}


def _make_result(criteria: SearchCriteria, count: int, *, empty_intersection: bool = False) -> SearchResult:
    resolved = tuple(
        ResolvedCommuteConstraint(
            constraint=c,
            destination=GeocodedLocation(
                query=c.destination_query,
                lat=37.50,
                lon=127.03,
                road_address=c.destination_query,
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
            lat=37.50 + i * 0.0005,
            lon=127.03,
            address=f"서울특별시 강남구 역삼동 {i}",
            latest_amount_manwon=30_000,
            latest_floor_space=60.0,
            latest_contract_date="2026-10-15",
        )
        for i in range(1, count + 1)
    ]
    return SearchResult(
        resolved_constraints=resolved,
        required_intersection_geojson=None if empty_intersection or count == 0 else dict(_ISO),
        candidates=cands,
        outcome=classify_outcome(count),
        total_matching_transactions=count,
    )


class _ScriptedSearchService:
    def __init__(self, handler: Callable[[SearchCriteria, int], SearchResult]) -> None:
        self._handler = handler
        self._lock = threading.Lock()
        self.calls: list[SearchCriteria] = []

    def search(self, criteria: SearchCriteria) -> SearchResult:
        with self._lock:
            self.calls.append(criteria)
            call_num = len(self.calls)
        return self._handler(criteria, call_num)


class _ScriptedLLM:
    def __init__(
        self,
        *,
        updates: Sequence[ConstraintUpdate] = (),
        feedbacks: Sequence[RelaxationFeedback] = (),
    ) -> None:
        self._updates = list(updates)
        self._feedbacks = list(feedbacks)
        self.relaxation_prompts: list[RelaxationAttempt | None] = []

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
        self.relaxation_prompts.append(relaxation)
        if relaxation is not None:
            return (
                f"Eased {', '.join(a.value for a in relaxation.actions_applied)} "
                f"(+{relaxation.additional_candidates}, total={candidate_count})"
            )
        if topic is not None:
            return f"Prompt for {topic.value}"
        return f"Outcome {outcome.value if outcome else 'none'} (count={candidate_count})"


class _ScriptedClassifier:
    def __init__(
        self,
        decisions: Sequence[RelaxationDecision] = (),
        *,
        gate: threading.Event | None = None,
        error: Exception | None = None,
    ) -> None:
        self._decisions = list(decisions)
        self._gate = gate
        self._error = error
        self.relaxation_calls: list[tuple[RelaxationAction, ...]] = []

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
        if self._gate is not None:
            self._gate.wait(timeout=5.0)
        self.relaxation_calls.append(tuple(available_actions))
        if self._error is not None:
            raise self._error
        if self._decisions:
            return self._decisions.pop(0)
        return RelaxationDecision(action=available_actions[0], mode=RelaxationMode.PROPOSE)


def _poll_until_settled(controller: WizardController, state: WizardState, timeout: float = 3.0) -> WizardState:
    deadline = time.monotonic() + timeout
    while state.relaxation_status is RelaxationStatus.RUNNING and time.monotonic() < deadline:
        time.sleep(0.01)
        state = controller.poll_relaxation(state)
    return state


def test_too_few_zero_candidates_triggers_non_blocking_background_relaxation_auto_apply() -> None:
    gate = threading.Event()
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=10,
        priority=Priority.REQUIRED,
    )
    partner = CommuteConstraint(
        label="Partner",
        destination_query="서울특별시 마포구 양화로 45",
        max_travel_minutes=10,
        priority=Priority.REQUIRED,
    )

    def search_handler(criteria: SearchCriteria, call_num: int) -> SearchResult:
        if call_num == 1:
            return _make_result(criteria, 0, empty_intersection=True)
        return _make_result(criteria, 6)

    llm = _ScriptedLLM(
        updates=[ConstraintUpdate(commute_constraints=(work, partner), budget_max_deposit=40_000)],
    )
    classifier = _ScriptedClassifier(
        decisions=[
            RelaxationDecision(
                action=RelaxationAction.EXPAND_COMMUTE,
                mode=RelaxationMode.AUTO_APPLY,
            )
        ],
        gate=gate,
    )
    search = _ScriptedSearchService(search_handler)
    controller = WizardController(search_service=search, llm=llm, classifier=classifier)

    # Initial handle_reply MUST NOT block waiting for the gated background job!
    state = controller.handle_reply(
        controller.initial_state(),
        "Work at 테헤란로 152 (10m) and Partner at 양화로 45 (10m), budget 4억",
    )

    assert state.resolved_outcome is SearchOutcome.TOO_FEW
    assert state.relaxation_status is RelaxationStatus.RUNNING
    assert state.last_result is not None
    assert len(state.last_result.candidates) == 0
    assert state.last_result.required_intersection_geojson is None
    assert "too_few" in state.current_prompt

    # Polling while still gated leaves state RUNNING
    assert controller.poll_relaxation(state).relaxation_status is RelaxationStatus.RUNNING

    # Release the background job and poll until ready
    gate.set()
    settled = _poll_until_settled(controller, state)

    assert settled.relaxation_status is RelaxationStatus.READY
    assert settled.pending_relaxation is not None
    assert settled.pending_relaxation.mode is RelaxationMode.AUTO_APPLY
    assert settled.pending_relaxation.actions_applied == (RelaxationAction.EXPAND_COMMUTE,)
    assert settled.pending_relaxation.additional_candidates == 6
    # Empty required intersection restricted available actions to EXPAND_COMMUTE only
    assert classifier.relaxation_calls == [(RelaxationAction.EXPAND_COMMUTE,)]
    # AUTO_APPLY updated active criteria and map result immediately
    assert settled.criteria.commute_constraints[0].max_travel_minutes == 25
    assert settled.last_result is not None
    assert len(settled.last_result.candidates) == 6
    assert "expand_commute" in settled.current_prompt
    assert "+6" in settled.current_prompt


def test_propose_mode_keeps_original_criteria_until_user_accepts() -> None:
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=15,
        priority=Priority.REQUIRED,
    )

    def search_handler(criteria: SearchCriteria, call_num: int) -> SearchResult:
        return _make_result(criteria, 1 if call_num == 1 else 5)

    llm = _ScriptedLLM(
        updates=[ConstraintUpdate(commute_constraints=(work,), budget_max_deposit=30_000)],
        feedbacks=[RelaxationFeedback(accept_relaxed=True)],
    )
    classifier = _ScriptedClassifier(
        decisions=[
            RelaxationDecision(
                action=RelaxationAction.INCREASE_BUDGET,
                mode=RelaxationMode.PROPOSE,
            )
        ]
    )
    search = _ScriptedSearchService(search_handler)
    controller = WizardController(search_service=search, llm=llm, classifier=classifier)

    state = controller.handle_reply(controller.initial_state(), "Work 15m, deposit 3억")
    settled = _poll_until_settled(controller, state)

    assert settled.relaxation_status is RelaxationStatus.READY
    assert settled.pending_relaxation is not None
    assert settled.pending_relaxation.mode is RelaxationMode.PROPOSE
    # PROPOSE keeps original criteria AND original displayed results until confirmed
    assert settled.criteria.budget.max_deposit == 30_000
    assert settled.last_result is not None
    assert len(settled.last_result.candidates) == 1
    assert len(settled.pending_relaxation.result.candidates) == 5

    # User accepts -> commits relaxed criteria, shows relaxed candidates, and transitions to TARGET_REACHED
    accepted = controller.handle_reply(settled, "Looks good, accept the higher budget.")
    assert accepted.criteria.budget.max_deposit == 36_000
    assert accepted.last_result is not None
    assert len(accepted.last_result.candidates) == 5
    assert accepted.resolved_outcome is SearchOutcome.TARGET_REACHED
    assert accepted.pending_relaxation is None
    assert accepted.relaxation_status is RelaxationStatus.IDLE


def test_reverting_and_locking_specific_constraints_updates_map_and_excludes_locked_action() -> None:
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=15,
        priority=Priority.REQUIRED,
    )

    # Call 1: initial (1 cand -> tooFew)
    # Call 2: bg step 1 EXPAND_COMMUTE (2 cands -> still tooFew, continues to step 2)
    # Call 3: bg step 2 INCREASE_BUDGET (7 cands -> targetReached)
    # Call 4: user reverts & locks budget -> re-search with expanded commute + original budget (2 cands -> tooFew)
    # Call 5: next bg relaxation runs without INCREASE_BUDGET (only unlocked actions) -> 5 cands
    counts = [1, 2, 7, 2, 5]

    def search_handler(criteria: SearchCriteria, call_num: int) -> SearchResult:
        idx = min(call_num - 1, len(counts) - 1)
        return _make_result(criteria, counts[idx])

    llm = _ScriptedLLM(
        updates=[
            ConstraintUpdate(
                commute_constraints=(work,),
                budget_max_deposit=30_000,
                housing_types=(HousingType.APARTMENT,),
            )
        ],
        feedbacks=[
            RelaxationFeedback(
                accept_relaxed=False,
                revert_actions=(RelaxationAction.INCREASE_BUDGET,),
                lock_actions=(RelaxationAction.INCREASE_BUDGET,),
                willing_actions=(RelaxationAction.EXPAND_COMMUTE,),
            )
        ],
    )
    classifier = _ScriptedClassifier(
        decisions=[
            RelaxationDecision(action=RelaxationAction.EXPAND_COMMUTE, mode=RelaxationMode.AUTO_APPLY),
            RelaxationDecision(action=RelaxationAction.INCREASE_BUDGET, mode=RelaxationMode.AUTO_APPLY),
            RelaxationDecision(action=RelaxationAction.BROADEN_HOUSING_TYPES, mode=RelaxationMode.PROPOSE),
        ]
    )
    search = _ScriptedSearchService(search_handler)
    controller = WizardController(search_service=search, llm=llm, classifier=classifier)

    state = controller.handle_reply(controller.initial_state(), "Work 15m, deposit 3억, apartment")
    settled = _poll_until_settled(controller, state)
    assert settled.pending_relaxation is not None
    assert settled.pending_relaxation.actions_applied == (
        RelaxationAction.EXPAND_COMMUTE,
        RelaxationAction.INCREASE_BUDGET,
    )
    assert settled.criteria.budget.max_deposit == 36_000
    assert settled.criteria.commute_constraints[0].max_travel_minutes == 30

    # User keeps expanded commute, reverts & locks budget
    reverted = controller.handle_reply(
        settled,
        "Keep the 30-minute commute, but revert my budget to 3억 and keep budget locked.",
    )
    assert reverted.criteria.budget.max_deposit == 30_000
    assert reverted.criteria.commute_constraints[0].max_travel_minutes == 30
    assert RelaxationAction.INCREASE_BUDGET in reverted.locked_relaxations
    assert reverted.last_result is not None
    assert len(reverted.last_result.candidates) == 2

    # Next background relaxation must NOT offer INCREASE_BUDGET
    next_settled = _poll_until_settled(controller, reverted)
    assert next_settled.pending_relaxation is not None
    assert RelaxationAction.INCREASE_BUDGET not in classifier.relaxation_calls[-1]
    assert next_settled.pending_relaxation.actions_applied == (
        RelaxationAction.BROADEN_HOUSING_TYPES,
    )


def test_user_reply_during_running_background_job_supersedes_stale_job() -> None:
    gate = threading.Event()
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=15,
        priority=Priority.REQUIRED,
    )

    def search_handler(criteria: SearchCriteria, call_num: int) -> SearchResult:
        if call_num == 1:
            return _make_result(criteria, 1)
        return _make_result(criteria, 8)

    llm = _ScriptedLLM(
        updates=[ConstraintUpdate(commute_constraints=(work,), housing_types=(HousingType.APARTMENT,))],
        feedbacks=[
            RelaxationFeedback(
                willing_actions=(RelaxationAction.BROADEN_HOUSING_TYPES,),
            )
        ],
    )
    classifier = _ScriptedClassifier(
        decisions=[
            RelaxationDecision(action=RelaxationAction.EXPAND_COMMUTE, mode=RelaxationMode.AUTO_APPLY)
        ],
        gate=gate,
    )
    search = _ScriptedSearchService(search_handler)
    controller = WizardController(search_service=search, llm=llm, classifier=classifier)

    state = controller.handle_reply(controller.initial_state(), "Work 15m, apartment")
    assert state.relaxation_status is RelaxationStatus.RUNNING

    # User replies before background job finishes
    updated = controller.handle_reply(state, "I'm open to villas and officetels too.")
    assert updated.criteria.housing_types is None
    assert updated.resolved_outcome is SearchOutcome.TARGET_REACHED
    assert updated.relaxation_status is RelaxationStatus.IDLE

    # Even after releasing the old background job, polling must not overwrite state
    gate.set()
    time.sleep(0.05)
    assert controller.poll_relaxation(updated) == updated


def test_background_relaxation_failure_sets_failed_status_without_crashing() -> None:
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=15,
        priority=Priority.REQUIRED,
    )
    llm = _ScriptedLLM(updates=[ConstraintUpdate(commute_constraints=(work,))])
    classifier = _ScriptedClassifier(error=ClassificationError("Jev offline"))
    search = _ScriptedSearchService(lambda c, _: _make_result(c, 1))
    controller = WizardController(search_service=search, llm=llm, classifier=classifier)

    state = controller.handle_reply(controller.initial_state(), "Work 15m")
    settled = _poll_until_settled(controller, state)

    assert settled.relaxation_status is RelaxationStatus.FAILED
    assert settled.relaxation_error is not None
    assert "Jev offline" in settled.relaxation_error
    assert settled.last_result is not None
    assert len(settled.last_result.candidates) == 1


def test_multistep_relaxation_propose_on_step2_prevents_silent_auto_apply() -> None:
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=15,
        priority=Priority.REQUIRED,
    )
    counts = [1, 2, 6]

    def search_handler(criteria: SearchCriteria, call_num: int) -> SearchResult:
        return _make_result(criteria, counts[min(call_num - 1, len(counts) - 1)])

    llm = _ScriptedLLM(
        updates=[ConstraintUpdate(commute_constraints=(work,), budget_max_deposit=30_000)]
    )
    classifier = _ScriptedClassifier(
        decisions=[
            RelaxationDecision(action=RelaxationAction.EXPAND_COMMUTE, mode=RelaxationMode.AUTO_APPLY),
            RelaxationDecision(action=RelaxationAction.INCREASE_BUDGET, mode=RelaxationMode.PROPOSE),
        ]
    )
    controller = WizardController(
        search_service=_ScriptedSearchService(search_handler),
        llm=llm,
        classifier=classifier,
    )

    state = controller.handle_reply(controller.initial_state(), "Work 15m, deposit 3억")
    settled = _poll_until_settled(controller, state)

    assert settled.pending_relaxation is not None
    assert settled.pending_relaxation.mode is RelaxationMode.PROPOSE
    # Because step 2 was PROPOSE, original criteria must stay unmutated until confirmed
    assert settled.criteria.budget.max_deposit == 30_000
    assert settled.criteria.commute_constraints[0].max_travel_minutes == 15
