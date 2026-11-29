"""Shared dispatch helpers that invoke diagnostic port seams when available."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any, Protocol, runtime_checkable

from optihome.domain import (
    AssessmentDiagnostics,
    Candidate,
    ClassificationChoiceDiagnostics,
    ClassifierCallDiagnostics,
    ConstraintUpdate,
    GeoPoint,
    IsochroneDiagnostics,
    LLMCallDiagnostics,
    NeighborhoodAssessment,
    NeighborhoodAssessmentStatus,
    QuestionTopic,
    RelaxationAction,
    RelaxationAttempt,
    RelaxationFeedback,
    RunContext,
    SearchCriteria,
    SearchOutcome,
    SearchResult,
    TransportMode,
    serialize_domain,
    summarize_geojson,
)
from optihome.ports import (
    Classifier,
    DiagnosticClassifier,
    DiagnosticGeocoder,
    DiagnosticHousingRepository,
    DiagnosticIsochroneProvider,
    DiagnosticLLMClient,
    DiagnosticNeighborhoodAssessor,
    GeocodeLookupResult,
    Geocoder,
    HousingQueryResult,
    HousingRepository,
    IsochroneLookupResult,
    IsochroneProvider,
    LLMCallResult,
    LLMClient,
    NeighborhoodAssessmentResult,
    NeighborhoodAssessor,
    RelaxationClassificationResult,
    TopicClassificationResult,
)


class SearchRunner(Protocol):
    """Minimal seam for executing a ``SearchCriteria`` query."""

    def search(self, criteria: SearchCriteria) -> SearchResult:
        """Execute a search for ``criteria`` and return a ``SearchResult``."""
        ...


@runtime_checkable
class DiagnosticSearchRunner(Protocol):
    """Extended ``SearchRunner`` seam accepting ``RunContext`` correlation metadata."""

    def search_with_context(
        self,
        criteria: SearchCriteria,
        *,
        run_context: RunContext | None = None,
    ) -> SearchResult:
        """Execute a search for ``criteria`` correlated to ``run_context``."""
        ...


def _elapsed_ms(start: float, clock: Callable[[], float]) -> float:
    return max(0.0, (clock() - start) * 1000.0)


def call_geocoder(
    geocoder: Geocoder,
    query: str,
    *,
    clock: Callable[[], float] = time.perf_counter,
) -> GeocodeLookupResult:
    """Invoke ``geocoder`` via its diagnostic seam if supported, else wrap the basic result."""
    if isinstance(geocoder, DiagnosticGeocoder):
        return geocoder.geocode_with_diagnostics(query)

    start = clock()
    location = geocoder.geocode(query)
    provider = getattr(geocoder, "provider_name", None)
    cleaned = query.strip()
    attempted = (provider,) if provider is not None and cleaned else ()
    duration_ms = _elapsed_ms(start, clock)
    if location is None:
        return GeocodeLookupResult.not_found(
            query=cleaned,
            duration_ms=duration_ms,
            attempted_providers=attempted,
        )
    return GeocodeLookupResult.matched(
        location,
        query=cleaned,
        provider=provider,
        provider_role="primary" if provider is not None else None,
        cache_hit=False,
        duration_ms=duration_ms,
        attempted_providers=attempted,
    )


def call_isochrone(
    provider: IsochroneProvider,
    *,
    point: GeoPoint,
    max_travel_minutes: int,
    transport_mode: TransportMode,
    destination_label: str = "",
    destination_query: str = "",
    clock: Callable[[], float] = time.perf_counter,
) -> IsochroneLookupResult:
    """Invoke ``provider`` via its diagnostic seam and enrich with destination metadata."""
    if isinstance(provider, DiagnosticIsochroneProvider):
        res = provider.get_isochrone_with_diagnostics(
            point=point,
            max_travel_minutes=max_travel_minutes,
            transport_mode=transport_mode,
        )
        diag = res.diagnostics
        enriched = replace(
            diag,
            destination_label=destination_label or diag.destination_label,
            destination_query=destination_query or diag.destination_query,
        )
        return IsochroneLookupResult(geometry=res.geometry, diagnostics=enriched)

    start = clock()
    geometry = provider.get_isochrone(
        point=point,
        max_travel_minutes=max_travel_minutes,
        transport_mode=transport_mode,
    )
    return IsochroneLookupResult(
        geometry=geometry,
        diagnostics=IsochroneDiagnostics(
            destination_label=destination_label,
            destination_query=destination_query,
            max_travel_minutes=int(max_travel_minutes),
            transport_mode=transport_mode,
            cache_hit=False,
            geometry_summary=summarize_geojson(geometry),
            duration_ms=_elapsed_ms(start, clock),
        ),
    )


def call_housing_query(
    repo: HousingRepository,
    area_geojson: Mapping[str, Any],
) -> HousingQueryResult:
    """Query all polygon records via the diagnostic housing seam if available."""
    if isinstance(repo, DiagnosticHousingRepository):
        return repo.query_transactions_with_diagnostics(area_geojson)

    transactions = repo.query_transactions_in_area(area_geojson)
    return HousingQueryResult(
        transactions=transactions,
        raw_record_count=len(transactions),
        excluded_precision_none=0,
    )


def call_llm_parse_constraints(
    llm: LLMClient,
    user_text: str,
    *,
    current_criteria: SearchCriteria,
    current_topic: QuestionTopic | None,
    clock: Callable[[], float] = time.perf_counter,
) -> LLMCallResult[ConstraintUpdate]:
    """Parse constraints via the diagnostic LLM seam if supported."""
    if isinstance(llm, DiagnosticLLMClient):
        return llm.parse_constraints_with_diagnostics(
            user_text,
            current_criteria=current_criteria,
            current_topic=current_topic,
        )

    start = clock()
    update = llm.parse_constraints(
        user_text,
        current_criteria=current_criteria,
        current_topic=current_topic,
    )
    return LLMCallResult(
        value=update,
        diagnostics=LLMCallDiagnostics(
            operation="parse_constraints",
            model=getattr(llm, "model", type(llm).__name__),
            prompt_payload=None,
            raw_text=None,
            parsed_output=repr(update),
            dropped_fields=(),
            duration_ms=_elapsed_ms(start, clock),
        ),
    )


def call_llm_parse_relaxation_reply(
    llm: LLMClient,
    user_text: str,
    *,
    current_criteria: SearchCriteria,
    pending_relaxation: RelaxationAttempt | None,
    locked_actions: frozenset[RelaxationAction],
    clock: Callable[[], float] = time.perf_counter,
) -> LLMCallResult[RelaxationFeedback]:
    """Parse a relaxation reply via the diagnostic LLM seam if supported."""
    if isinstance(llm, DiagnosticLLMClient):
        return llm.parse_relaxation_reply_with_diagnostics(
            user_text,
            current_criteria=current_criteria,
            pending_relaxation=pending_relaxation,
            locked_actions=locked_actions,
        )

    start = clock()
    feedback = llm.parse_relaxation_reply(
        user_text,
        current_criteria=current_criteria,
        pending_relaxation=pending_relaxation,
        locked_actions=locked_actions,
    )
    return LLMCallResult(
        value=feedback,
        diagnostics=LLMCallDiagnostics(
            operation="parse_relaxation_reply",
            model=getattr(llm, "model", type(llm).__name__),
            prompt_payload=None,
            raw_text=None,
            parsed_output=repr(feedback),
            dropped_fields=(),
            duration_ms=_elapsed_ms(start, clock),
        ),
    )


def call_llm_generate_prompt(
    llm: LLMClient,
    *,
    topic: QuestionTopic | None,
    outcome: SearchOutcome | None,
    criteria: SearchCriteria,
    candidate_count: int | None,
    last_user_text: str | None = None,
    relaxation: RelaxationAttempt | None = None,
    clock: Callable[[], float] = time.perf_counter,
) -> LLMCallResult[str]:
    """Generate a prompt via the diagnostic LLM seam if supported."""
    if isinstance(llm, DiagnosticLLMClient):
        return llm.generate_prompt_with_diagnostics(
            topic=topic,
            outcome=outcome,
            criteria=criteria,
            candidate_count=candidate_count,
            last_user_text=last_user_text,
            relaxation=relaxation,
        )

    start = clock()
    prompt = llm.generate_prompt(
        topic=topic,
        outcome=outcome,
        criteria=criteria,
        candidate_count=candidate_count,
        last_user_text=last_user_text,
        relaxation=relaxation,
    )
    return LLMCallResult(
        value=prompt,
        diagnostics=LLMCallDiagnostics(
            operation="generate_prompt",
            model=getattr(llm, "model", type(llm).__name__),
            prompt_payload=None,
            raw_text=prompt,
            parsed_output=prompt,
            dropped_fields=(),
            duration_ms=_elapsed_ms(start, clock),
        ),
    )


def call_classifier_topic(
    classifier: Classifier,
    *,
    available_topics: Sequence[QuestionTopic],
    criteria: SearchCriteria,
    candidate_count: int,
    last_user_text: str | None = None,
    clock: Callable[[], float] = time.perf_counter,
) -> TopicClassificationResult:
    """Choose the next narrowing topic via the diagnostic classifier seam if supported."""
    if isinstance(classifier, DiagnosticClassifier):
        return classifier.choose_next_topic_with_diagnostics(
            available_topics=available_topics,
            criteria=criteria,
            candidate_count=candidate_count,
            last_user_text=last_user_text,
        )

    start = clock()
    topic = classifier.choose_next_topic(
        available_topics=available_topics,
        criteria=criteria,
        candidate_count=candidate_count,
        last_user_text=last_user_text,
    )
    return TopicClassificationResult(
        topic=topic,
        diagnostics=ClassifierCallDiagnostics(
            operation="choose_next_topic",
            model=getattr(classifier, "model", type(classifier).__name__),
            input_summary=serialize_domain(
                {
                    "candidate_count": candidate_count,
                    "last_user_text": last_user_text or "",
                    "criteria": criteria,
                }
            ),
            choices={
                "next_topic": ClassificationChoiceDiagnostics(
                    question="next_topic",
                    choice=topic.value,
                    confidence=None,
                    probabilities={},
                )
            },
            duration_ms=_elapsed_ms(start, clock),
        ),
    )


def call_classifier_relaxation(
    classifier: Classifier,
    *,
    available_actions: Sequence[RelaxationAction],
    criteria: SearchCriteria,
    candidate_count: int,
    last_user_text: str | None = None,
    clock: Callable[[], float] = time.perf_counter,
) -> RelaxationClassificationResult:
    """Choose a relaxation action/mode via the diagnostic classifier seam if supported."""
    if isinstance(classifier, DiagnosticClassifier):
        return classifier.choose_relaxation_with_diagnostics(
            available_actions=available_actions,
            criteria=criteria,
            candidate_count=candidate_count,
            last_user_text=last_user_text,
        )

    start = clock()
    decision = classifier.choose_relaxation(
        available_actions=available_actions,
        criteria=criteria,
        candidate_count=candidate_count,
        last_user_text=last_user_text,
    )
    return RelaxationClassificationResult(
        decision=decision,
        diagnostics=ClassifierCallDiagnostics(
            operation="choose_relaxation",
            model=getattr(classifier, "model", type(classifier).__name__),
            input_summary=serialize_domain(
                {
                    "candidate_count": candidate_count,
                    "last_user_text": last_user_text or "",
                    "criteria": criteria,
                }
            ),
            choices={
                "relaxation_action": ClassificationChoiceDiagnostics(
                    question="relaxation_action",
                    choice=decision.action.value,
                    confidence=None,
                    probabilities={},
                ),
                "relaxation_mode": ClassificationChoiceDiagnostics(
                    question="relaxation_mode",
                    choice=decision.mode.value,
                    confidence=None,
                    probabilities={},
                ),
            },
            duration_ms=_elapsed_ms(start, clock),
        ),
    )


def call_assessor(
    assessor: NeighborhoodAssessor,
    candidate: Candidate,
    *,
    criteria: SearchCriteria,
    run_context: RunContext | None = None,
    clock: Callable[[], float] = time.perf_counter,
) -> NeighborhoodAssessmentResult:
    """Run neighborhood assessment via its diagnostic seam if supported."""
    if isinstance(assessor, DiagnosticNeighborhoodAssessor):
        res = assessor.assess_with_diagnostics(candidate, criteria=criteria)
        diag = res.diagnostics
        return NeighborhoodAssessmentResult(
            assessment=res.assessment,
            diagnostics=replace(
                diag,
                run_id=run_context.run_id if run_context is not None else diag.run_id,
                step_number=(
                    run_context.step_number if run_context is not None else diag.step_number
                ),
            ),
        )

    start = clock()
    assessment: NeighborhoodAssessment | None = assessor.assess(candidate, criteria=criteria)
    return NeighborhoodAssessmentResult(
        assessment=assessment,
        diagnostics=AssessmentDiagnostics(
            cache_hit=False,
            outcome=(
                NeighborhoodAssessmentStatus.READY
                if assessment is not None
                else NeighborhoodAssessmentStatus.UNAVAILABLE
            ),
            model=getattr(assessor, "model", type(assessor).__name__),
            duration_ms=_elapsed_ms(start, clock),
            run_id=run_context.run_id if run_context is not None else None,
            step_number=run_context.step_number if run_context is not None else None,
        ),
    )


def run_search_with_context(
    search_service: SearchRunner,
    criteria: SearchCriteria,
    *,
    run_context: RunContext | None = None,
) -> SearchResult:
    """Invoke ``search_service`` via its context-aware diagnostic seam if supported."""
    if isinstance(search_service, DiagnosticSearchRunner):
        return search_service.search_with_context(criteria, run_context=run_context)
    return search_service.search(criteria)
