"""Application service implementing the adaptive guided wizard state machine."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Protocol

from optihome.app.search import DestinationNotFoundError
from optihome.domain import (
    NARROWING_TOPICS,
    Budget,
    QuestionTopic,
    SearchCriteria,
    SearchOutcome,
    SearchResult,
    merge_criteria,
    resolve_outcome,
    topics_populated_by,
)
from optihome.ports import Classifier, LLMClient

INITIAL_WIZARD_PROMPT: str = (
    "Tell me what kind of home you're looking for — where do you need to commute to "
    "(and your max travel time), plus any budget, deal type (매매/전세/월세), housing type, "
    "or minimum floor space you already have in mind."
)


class SearchRunner(Protocol):
    """Minimal seam for executing a ``SearchCriteria`` query."""

    def search(self, criteria: SearchCriteria) -> SearchResult:
        """Execute a search for ``criteria`` and return a ``SearchResult``."""
        ...


@dataclass(frozen=True, slots=True)
class WizardState:
    """Immutable session state for the adaptive guided wizard."""

    criteria: SearchCriteria
    answered_topics: frozenset[QuestionTopic]
    current_topic: QuestionTopic | None
    current_prompt: str
    step_number: int
    last_result: SearchResult | None
    resolved_outcome: SearchOutcome | None
    last_user_text: str | None = None
    error_message: str | None = None


class WizardController:
    """Drive the adaptive guided wizard turn-by-turn via ``LLMClient`` and ``Classifier``."""

    def __init__(
        self,
        *,
        search_service: SearchRunner,
        llm: LLMClient,
        classifier: Classifier,
    ) -> None:
        self._search_service = search_service
        self._llm = llm
        self._classifier = classifier

    @staticmethod
    def initial_state() -> WizardState:
        """Create the initial wizard state for a fresh session."""
        return WizardState(
            criteria=SearchCriteria(commute_constraints=(), budget=Budget()),
            answered_topics=frozenset(),
            current_topic=QuestionTopic.COMMUTE,
            current_prompt=INITIAL_WIZARD_PROMPT,
            step_number=1,
            last_result=None,
            resolved_outcome=None,
        )

    def handle_reply(self, state: WizardState, user_text: str) -> WizardState:
        """Process one free-text user reply and return the next ``WizardState``.

        - Parses all mentioned constraints in a single turn via ``LLMClient``.
        - Runs ``SearchRunner.search`` once at least one required ``CommuteConstraint`` exists.
        - Uses ``Classifier`` (Jev, with no fallback) whenever ``SearchOutcome`` is ``TOO_MANY``
          and unanswered narrowing topics remain.
        - Applies ``resolve_outcome`` to transition ``TOO_MANY`` -> ``TARGET_REACHED`` once all
          narrowing topics are exhausted, keeping all candidates on ``last_result``.
        """
        cleaned = user_text.strip()
        if not cleaned:
            return replace(state, error_message="Please enter a reply to continue.")

        update = self._llm.parse_constraints(
            cleaned,
            current_criteria=state.criteria,
            current_topic=state.current_topic,
        )
        new_criteria = merge_criteria(state.criteria, update)
        populated = topics_populated_by(update, new_criteria)
        answered = set(state.answered_topics) | set(populated)

        has_required_commute = new_criteria.has_required_commute
        if state.current_topic is not None and (
            state.current_topic is not QuestionTopic.COMMUTE or has_required_commute
        ):
            answered.add(state.current_topic)

        if not has_required_commute:
            prompt = self._llm.generate_prompt(
                topic=QuestionTopic.COMMUTE,
                outcome=None,
                criteria=new_criteria,
                candidate_count=None,
                last_user_text=cleaned,
            )
            return WizardState(
                criteria=new_criteria,
                answered_topics=frozenset(answered),
                current_topic=QuestionTopic.COMMUTE,
                current_prompt=prompt,
                step_number=state.step_number + 1,
                last_result=state.last_result,
                resolved_outcome=None,
                last_user_text=cleaned,
                error_message=None,
            )

        try:
            result = self._search_service.search(new_criteria)
        except DestinationNotFoundError as exc:
            non_commute_update = replace(update, commute_constraints=())
            preserved_criteria = merge_criteria(state.criteria, non_commute_update)
            preserved_answered = set(state.answered_topics) | set(
                topics_populated_by(non_commute_update, preserved_criteria)
            )
            recovery_topic = (
                state.current_topic
                if preserved_criteria.has_required_commute
                else QuestionTopic.COMMUTE
            )
            return WizardState(
                criteria=preserved_criteria,
                answered_topics=frozenset(preserved_answered),
                current_topic=recovery_topic,
                current_prompt=state.current_prompt,
                step_number=state.step_number,
                last_result=state.last_result,
                resolved_outcome=state.resolved_outcome,
                last_user_text=cleaned,
                error_message=f"{exc}. Please enter a more specific road or jibun address.",
            )

        unanswered = [topic for topic in NARROWING_TOPICS if topic not in answered]
        resolved = resolve_outcome(result.outcome, has_unanswered_topics=bool(unanswered))

        if resolved is SearchOutcome.TOO_MANY:
            next_topic: QuestionTopic | None = self._classifier.choose_next_topic(
                available_topics=unanswered,
                criteria=new_criteria,
                candidate_count=len(result.candidates),
                last_user_text=cleaned,
            )
        else:
            next_topic = None

        prompt = self._llm.generate_prompt(
            topic=next_topic,
            outcome=resolved,
            criteria=new_criteria,
            candidate_count=len(result.candidates),
            last_user_text=cleaned,
        )

        return WizardState(
            criteria=new_criteria,
            answered_topics=frozenset(answered),
            current_topic=next_topic,
            current_prompt=prompt,
            step_number=state.step_number + 1,
            last_result=result,
            resolved_outcome=resolved,
            last_user_text=cleaned,
            error_message=None,
        )
