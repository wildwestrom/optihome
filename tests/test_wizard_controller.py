"""Tests for the adaptive guided wizard state machine (optihome.app.wizard)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

import pytest

from optihome.app.search import DestinationNotFoundError
from optihome.app.wizard import WizardController
from optihome.domain import (
    Budget,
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
    ResolvedCommuteConstraint,
    SearchCriteria,
    SearchOutcome,
    SearchResult,
    SortCriterion,
    TransportMode,
    classify_outcome,
)
from optihome.ports import ClassificationError

SAMPLE_ISOCHRONE: dict[str, object] = {
    "type": "Polygon",
    "coordinates": [
        [[127.0, 37.49], [127.06, 37.49], [127.06, 37.52], [127.0, 37.52], [127.0, 37.49]]
    ],
}


def _make_search_result(criteria: SearchCriteria, candidate_count: int) -> SearchResult:
    resolved = tuple(
        ResolvedCommuteConstraint(
            constraint=c,
            destination=GeocodedLocation(
                query=c.destination_query,
                lat=37.50,
                lon=127.03,
                road_address=c.destination_query,
            ),
            isochrone_geojson=dict(SAMPLE_ISOCHRONE),
        )
        for c in criteria.commute_constraints
    )
    candidates = [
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
        for i in range(1, candidate_count + 1)
    ]
    return SearchResult(
        resolved_constraints=resolved,
        required_intersection_geojson=dict(SAMPLE_ISOCHRONE) if candidate_count > 0 else None,
        candidates=candidates,
        outcome=classify_outcome(candidate_count),
        total_matching_transactions=candidate_count,
    )


class FakeSearchService:
    def __init__(self, counts: Sequence[int] | None = None, *, error: Exception | None = None) -> None:
        self._counts = list(counts or [15])
        self._error = error
        self.calls: list[SearchCriteria] = []

    def search(self, criteria: SearchCriteria) -> SearchResult:
        self.calls.append(criteria)
        if self._error is not None:
            raise self._error
        count = self._counts.pop(0) if len(self._counts) > 1 else self._counts[0]
        return _make_search_result(criteria, count)


class FakeLLMClient:
    def __init__(self, updates: Sequence[ConstraintUpdate]) -> None:
        self._updates = list(updates)
        self.parse_calls: list[tuple[str, QuestionTopic | None]] = []
        self.prompt_calls: list[tuple[QuestionTopic | None, SearchOutcome | None, int | None]] = []

    def parse_constraints(
        self,
        user_text: str,
        *,
        current_criteria: SearchCriteria,
        current_topic: QuestionTopic | None,
    ) -> ConstraintUpdate:
        self.parse_calls.append((user_text, current_topic))
        return self._updates.pop(0) if len(self._updates) > 1 else self._updates[0]

    def parse_relaxation_reply(
        self,
        user_text: str,
        *,
        current_criteria: SearchCriteria,
        pending_relaxation: RelaxationAttempt | None,
        locked_actions: frozenset[RelaxationAction],
    ) -> RelaxationFeedback:
        return RelaxationFeedback()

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
        self.prompt_calls.append((topic, outcome, candidate_count))
        if topic is not None:
            return f"Prompt for {topic.value} (count={candidate_count})"
        return f"Summary for {outcome.value if outcome else 'none'} (count={candidate_count})"


class FakeClassifier:
    def __init__(
        self,
        chosen_sequence: Sequence[QuestionTopic] | None = None,
        *,
        error: Exception | None = None,
    ) -> None:
        self._chosen = list(chosen_sequence or [])
        self._error = error
        self.calls: list[tuple[QuestionTopic, ...]] = []

    def choose_next_topic(
        self,
        *,
        available_topics: Sequence[QuestionTopic],
        criteria: SearchCriteria,
        candidate_count: int,
        last_user_text: str | None = None,
    ) -> QuestionTopic:
        self.calls.append(tuple(available_topics))
        if self._error is not None:
            raise self._error
        if self._chosen:
            return self._chosen.pop(0)
        return available_topics[0]

    def choose_relaxation(
        self,
        *,
        available_actions: Sequence[RelaxationAction],
        criteria: SearchCriteria,
        candidate_count: int,
        last_user_text: str | None = None,
    ) -> RelaxationDecision:
        if self._error is not None:
            raise self._error
        return RelaxationDecision(action=available_actions[0], mode=RelaxationMode.PROPOSE)


def test_single_turn_multi_constraint_extraction_populates_all_fields_and_routes_remaining() -> None:
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
        transport_mode=TransportMode.PUBLIC_TRANSPORT,
    )
    llm = FakeLLMClient(
        [
            ConstraintUpdate(
                commute_constraints=(work,),
                budget_max_deposit=50_000,
                deals=(Deal.JEONSE,),
                housing_types=(HousingType.APARTMENT,),
                min_floor_space=59.0,
            )
        ]
    )
    classifier = FakeClassifier([QuestionTopic.EXTRA_COMMUTE])
    search = FakeSearchService([25])
    controller = WizardController(search_service=search, llm=llm, classifier=classifier)

    state = controller.initial_state()
    next_state = controller.handle_reply(
        state,
        "I work at 테헤란로 152 within 30m, jeonse apartment under 5억, at least 59m²",
    )

    assert next_state.criteria.commute_constraints == (work,)
    assert next_state.criteria.budget == Budget(max_deposit=50_000)
    assert next_state.criteria.deals == (Deal.JEONSE,)
    assert next_state.criteria.housing_types == (HousingType.APARTMENT,)
    assert next_state.criteria.min_floor_space == 59.0

    assert next_state.last_result is not None
    assert len(next_state.last_result.candidates) == 25
    assert next_state.resolved_outcome is SearchOutcome.TOO_MANY

    # Only EXTRA_COMMUTE remained unanswered, so Jev was asked to choose from it
    assert classifier.calls == [(QuestionTopic.EXTRA_COMMUTE,)]
    assert next_state.current_topic is QuestionTopic.EXTRA_COMMUTE
    assert "extra_commute" in next_state.current_prompt
    assert next_state.step_number == 2


def test_too_many_with_all_topics_exhausted_resolves_to_target_reached_keeping_all_points() -> None:
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    llm = FakeLLMClient(
        [
            ConstraintUpdate(
                commute_constraints=(work,),
                budget_max_deposit=50_000,
                deals=(Deal.JEONSE,),
                housing_types=(HousingType.APARTMENT,),
                min_floor_space=59.0,
            ),
            ConstraintUpdate(),  # User says "no other destinations" on EXTRA_COMMUTE
        ]
    )
    classifier = FakeClassifier([QuestionTopic.EXTRA_COMMUTE])
    search = FakeSearchService([25, 25])
    controller = WizardController(search_service=search, llm=llm, classifier=classifier)

    state = controller.initial_state()
    state = controller.handle_reply(state, "work + budget + deal + housing + floor space")
    assert state.current_topic is QuestionTopic.EXTRA_COMMUTE
    assert len(classifier.calls) == 1

    final_state = controller.handle_reply(state, "No other places, just my office.")

    assert final_state.resolved_outcome is SearchOutcome.TARGET_REACHED
    assert final_state.current_topic is None
    assert final_state.last_result is not None
    # All 25 points remain preserved for the map even though ranked list displays top 10
    assert len(final_state.last_result.candidates) == 25
    # Classifier was NOT called once topics were exhausted
    assert len(classifier.calls) == 1
    assert "target_reached" in final_state.current_prompt


def test_non_commute_reply_before_commute_preserves_constraints_and_asks_for_commute() -> None:
    llm = FakeLLMClient([ConstraintUpdate(budget_max_deposit=40_000, deals=(Deal.JEONSE,))])
    classifier = FakeClassifier()
    search = FakeSearchService([15])
    controller = WizardController(search_service=search, llm=llm, classifier=classifier)

    state = controller.handle_reply(controller.initial_state(), "Looking for jeonse under 4억")

    assert search.calls == []
    assert classifier.calls == []
    assert state.criteria.budget == Budget(max_deposit=40_000)
    assert state.criteria.deals == (Deal.JEONSE,)
    assert QuestionTopic.BUDGET in state.answered_topics
    assert QuestionTopic.DEAL in state.answered_topics
    assert QuestionTopic.COMMUTE not in state.answered_topics
    assert state.current_topic is QuestionTopic.COMMUTE
    assert state.last_result is None
    assert state.resolved_outcome is None


def test_destination_not_found_preserves_non_commute_updates_and_sets_error() -> None:
    bad_work = CommuteConstraint(
        label="Work",
        destination_query="존재하지않는주소 99999",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    llm = FakeLLMClient([ConstraintUpdate(commute_constraints=(bad_work,), budget_max_sale=90_000)])
    classifier = FakeClassifier()
    search = FakeSearchService(error=DestinationNotFoundError("Could not geocode destination"))
    controller = WizardController(search_service=search, llm=llm, classifier=classifier)

    state = controller.handle_reply(controller.initial_state(), "bad address, sale under 9억")

    assert state.error_message is not None
    assert "Could not geocode" in state.error_message
    assert state.criteria.budget == Budget(max_sale=90_000)
    assert state.criteria.commute_constraints == ()
    assert state.current_topic is QuestionTopic.COMMUTE


def test_destination_not_found_on_extra_commute_preserves_extra_commute_topic() -> None:
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    bad_extra = CommuteConstraint(
        label="Partner",
        destination_query="존재하지않는주소 99999",
        max_travel_minutes=30,
        priority=Priority.PREFERRED,
    )
    llm = FakeLLMClient(
        [
            ConstraintUpdate(
                commute_constraints=(work,),
                budget_max_deposit=50_000,
                deals=(Deal.JEONSE,),
                housing_types=(HousingType.APARTMENT,),
                min_floor_space=59.0,
            ),
            ConstraintUpdate(commute_constraints=(bad_extra,)),
        ]
    )
    classifier = FakeClassifier([QuestionTopic.EXTRA_COMMUTE])

    class _FailOnSecondSearch:
        def __init__(self) -> None:
            self._n = 0

        def search(self, criteria: SearchCriteria) -> SearchResult:
            self._n += 1
            if self._n == 2:
                raise DestinationNotFoundError("Could not geocode Partner")
            return _make_search_result(criteria, 20)

    controller = WizardController(
        search_service=_FailOnSecondSearch(),
        llm=llm,
        classifier=classifier,
    )
    state = controller.handle_reply(controller.initial_state(), "work + all filters")
    assert state.current_topic is QuestionTopic.EXTRA_COMMUTE

    errored = controller.handle_reply(state, "Partner at 존재하지않는주소 99999")
    assert errored.error_message is not None
    assert errored.current_topic is QuestionTopic.EXTRA_COMMUTE
    assert errored.criteria.commute_constraints == (work,)


def test_classifier_error_propagates_with_no_fallback() -> None:
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    llm = FakeLLMClient([ConstraintUpdate(commute_constraints=(work,))])
    classifier = FakeClassifier(error=ClassificationError("Jev unavailable"))
    search = FakeSearchService([30])
    controller = WizardController(search_service=search, llm=llm, classifier=classifier)

    with pytest.raises(ClassificationError, match="Jev unavailable"):
        controller.handle_reply(controller.initial_state(), "I work at 테헤란로 152 within 30m")


def test_too_few_outcome_preserves_candidates_and_prompts_for_adjustment() -> None:
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=10,
        priority=Priority.REQUIRED,
    )
    llm = FakeLLMClient([ConstraintUpdate(commute_constraints=(work,))])
    classifier = FakeClassifier()
    search = FakeSearchService([1])
    controller = WizardController(search_service=search, llm=llm, classifier=classifier)

    state = controller.handle_reply(controller.initial_state(), "Work at 테헤란로 152 within 10m")

    assert state.resolved_outcome is SearchOutcome.TOO_FEW
    assert state.last_result is not None
    assert len(state.last_result.candidates) == 1
    assert classifier.calls == []
    assert "too_few" in state.current_prompt


def test_duplicate_label_second_commute_in_wizard_preserves_both_and_disambiguates() -> None:
    first_work = CommuteConstraint(
        label="직장",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    second_work = CommuteConstraint(
        label="직장",
        destination_query="서울특별시 영등포구 여의대로 108",
        max_travel_minutes=40,
        priority=Priority.PREFERRED,
    )
    llm = FakeLLMClient(
        [
            ConstraintUpdate(commute_constraints=(first_work,)),
            ConstraintUpdate(commute_constraints=(second_work,)),
        ]
    )
    classifier = FakeClassifier([QuestionTopic.EXTRA_COMMUTE, QuestionTopic.BUDGET])
    search = FakeSearchService([20, 20])
    controller = WizardController(search_service=search, llm=llm, classifier=classifier)

    state = controller.handle_reply(controller.initial_state(), "강남 테헤란로 152 직장 30분 필수")
    next_state = controller.handle_reply(state, "여의대로 108도 40분 이내면 좋겠어요")

    assert len(next_state.criteria.commute_constraints) == 2
    assert next_state.criteria.commute_constraints[0] == first_work
    assert next_state.criteria.commute_constraints[1].label == "직장 (2)"
    assert next_state.criteria.commute_constraints[1].destination_query == "서울특별시 영등포구 여의대로 108"
    assert next_state.criteria.commute_constraints[1].priority is Priority.PREFERRED


def test_sort_only_chat_reply_reorders_immediately_without_rescanning_or_marking_topic() -> None:
    work = CommuteConstraint(
        label="직장",
        destination_query="강남역",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    llm = FakeLLMClient(
        [
            ConstraintUpdate(commute_constraints=(work,)),
            ConstraintUpdate(sort_criterion=SortCriterion.lowest_price()),
        ]
    )
    classifier = FakeClassifier([QuestionTopic.BUDGET])
    search = FakeSearchService([20])
    controller = WizardController(search_service=search, llm=llm, classifier=classifier)

    s1 = controller.handle_reply(controller.initial_state(), "강남역 30분 이내")
    assert s1.current_topic is QuestionTopic.BUDGET
    assert len(search.calls) == 1
    assert s1.last_result is not None
    # FakeSearchService assigns increasing latest_amount_manwon (10_000, 11_000, ...);
    # reverse them to confirm sort-only turn re-orders immediately.
    reversed_result = SearchResult(
        resolved_constraints=s1.last_result.resolved_constraints,
        required_intersection_geojson=s1.last_result.required_intersection_geojson,
        candidates=list(reversed(s1.last_result.candidates)),
        outcome=s1.last_result.outcome,
        total_matching_transactions=s1.last_result.total_matching_transactions,
    )
    s1_rev = replace(s1, last_result=reversed_result)

    s2 = controller.handle_reply(s1_rev, "가격 낮은 순으로 정렬해줘")
    # Did not re-run search_service.search, did not falsely answer BUDGET topic
    assert len(search.calls) == 1
    assert s2.criteria.sort_criterion == SortCriterion.lowest_price()
    assert s2.current_topic is QuestionTopic.BUDGET
    assert QuestionTopic.BUDGET not in s2.answered_topics
    assert s2.last_result is not None
    prices = [c.latest_amount_manwon for c in s2.last_result.candidates]
    assert prices == sorted(prices)

    # Direct UI set_sort_criterion switches to largest_floor_space cleanly
    s3 = controller.set_sort_criterion(s2, SortCriterion.largest_floor_space())
    assert s3.criteria.sort_criterion == SortCriterion.largest_floor_space()
    assert len(search.calls) == 1
