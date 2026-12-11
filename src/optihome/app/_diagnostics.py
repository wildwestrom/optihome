"""Shared dispatch helpers that invoke diagnostic port seams when available."""

from __future__ import annotations

import contextvars
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import replace
from typing import Any, Protocol, TypeVar, runtime_checkable

from optihome.app.run_logger import RunLogger
from optihome.domain import (
    AssessmentDiagnostics,
    Candidate,
    ClassificationChoiceDiagnostics,
    ClassifierCallDiagnostics,
    ConstraintUpdate,
    ErrorDiagnostics,
    GeoPoint,
    IsochroneDiagnostics,
    LiveListingDiagnostics,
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
    candidate_key,
    serialize_domain,
    summarize_geojson,
)
from optihome.ports import (
    ClassificationError,
    Classifier,
    DiagnosticClassifier,
    DiagnosticGeocoder,
    DiagnosticHousingRepository,
    DiagnosticIsochroneProvider,
    DiagnosticLiveListingProvider,
    DiagnosticLLMClient,
    DiagnosticNeighborhoodAssessor,
    GeocodeLookupResult,
    Geocoder,
    HousingQueryResult,
    HousingRepository,
    IsochroneLookupResult,
    IsochroneProvider,
    LiveListingLookupResult,
    LiveListingProvider,
    LLMCallResult,
    LLMClient,
    LLMError,
    NeighborhoodAssessmentResult,
    NeighborhoodAssessor,
    RelaxationClassificationResult,
    TopicClassificationResult,
)


class _HasDiagnostics(Protocol):
    @property
    def diagnostics(self) -> Any: ...


_DiagResultT = TypeVar("_DiagResultT", bound=_HasDiagnostics)
_TRACE_CANCEL_EVENT: contextvars.ContextVar[threading.Event | None] = contextvars.ContextVar(
    "optihome_trace_cancel_event",
    default=None,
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


def elapsed_ms(start: float, clock: Callable[[], float]) -> float:
    """Return non-negative elapsed milliseconds since ``start``."""
    return max(0.0, (clock() - start) * 1000.0)


def _adapter_model_name(adapter: Any) -> str:
    return str(getattr(adapter, "model", type(adapter).__name__))


@contextmanager
def trace_cancellation_guard(cancel_event: threading.Event | None) -> Iterator[None]:
    """Suppress diagnostic trace emission in this execution context once ``cancel_event`` is set."""
    token = _TRACE_CANCEL_EVENT.set(cancel_event)
    try:
        yield
    finally:
        _TRACE_CANCEL_EVENT.reset(token)


def emit_trace_event(
    run_logger: RunLogger | None,
    run_context: RunContext | None,
    *,
    event: str,
    payload: Mapping[str, Any] | None = None,
    duration_ms: float | None = None,
) -> None:
    """Emit a payload trace event to ``run_logger`` unless suppressed by a cancelled worker guard."""
    if run_logger is None or run_context is None:
        return
    cancel_event = _TRACE_CANCEL_EVENT.get()
    if cancel_event is not None and cancel_event.is_set():
        return
    run_logger.log(
        run_id=run_context.run_id,
        step=run_context.step_number,
        event=event,
        payload=payload,
        duration_ms=duration_ms,
        cancel_event=cancel_event,
    )


def emit_diagnostic_trace(
    run_logger: RunLogger | None,
    run_context: RunContext | None,
    *,
    event: str,
    diagnostics: Any,
) -> None:
    """Emit a diagnostic payload to ``run_logger`` unless suppressed by a cancelled worker guard."""
    if run_logger is None or run_context is None:
        return
    cancel_event = _TRACE_CANCEL_EVENT.get()
    if cancel_event is not None and cancel_event.is_set():
        return
    run_logger.log_diagnostic(
        run_id=run_context.run_id,
        step=run_context.step_number,
        event=event,
        diagnostics=diagnostics,
        cancel_event=cancel_event,
    )


def _attach_run_context_error(
    error: ErrorDiagnostics | None,
    exc: BaseException,
    run_context: RunContext | None,
) -> ErrorDiagnostics:
    if error is None:
        return ErrorDiagnostics.from_exception(exc, run_context=run_context)
    if run_context is not None and (error.run_id is None or error.step_number is None):
        return replace(
            error,
            run_id=run_context.run_id,
            step_number=run_context.step_number,
        )
    return error


def _invoke_logged_diagnostic(
    *,
    event: str,
    invoke: Callable[[], _DiagResultT],
    fallback_error_diag: Callable[[BaseException, float], Any],
    clock: Callable[[], float],
    run_logger: RunLogger | None,
    run_context: RunContext | None,
) -> _DiagResultT:
    start = clock()
    try:
        res = invoke()
    except Exception as exc:
        if isinstance(exc, (LLMError, ClassificationError)) and exc.diagnostics is not None:
            diag: Any = replace(
                exc.diagnostics,
                error=_attach_run_context_error(exc.diagnostics.error, exc, run_context),
            )
        else:
            diag = fallback_error_diag(exc, elapsed_ms(start, clock))
        emit_diagnostic_trace(run_logger, run_context, event=event, diagnostics=diag)
        raise
    emit_diagnostic_trace(run_logger, run_context, event=event, diagnostics=res.diagnostics)
    return res


def _invoke_llm_logged(
    llm: LLMClient,
    *,
    operation: str,
    invoke: Callable[[], LLMCallResult[Any]],
    clock: Callable[[], float],
    run_logger: RunLogger | None,
    run_context: RunContext | None,
) -> Any:
    return _invoke_logged_diagnostic(
        event="llm_call",
        invoke=invoke,
        fallback_error_diag=lambda exc, duration_ms: LLMCallDiagnostics(
            operation=operation,
            model=_adapter_model_name(llm),
            prompt_payload=None,
            raw_text=None,
            parsed_output=None,
            dropped_fields=(),
            duration_ms=duration_ms,
            error=ErrorDiagnostics.from_exception(exc, run_context=run_context),
        ),
        clock=clock,
        run_logger=run_logger,
        run_context=run_context,
    )


def _classifier_input_summary(
    *,
    criteria: SearchCriteria,
    candidate_count: int,
    last_user_text: str | None,
) -> dict[str, Any]:
    summary: dict[str, Any] = serialize_domain(
        {
            "candidate_count": candidate_count,
            "last_user_text": last_user_text or "",
            "criteria": criteria,
        }
    )
    return summary


def _invoke_classifier_logged(
    classifier: Classifier,
    *,
    operation: str,
    input_summary: dict[str, Any],
    invoke: Callable[[], _DiagResultT],
    clock: Callable[[], float],
    run_logger: RunLogger | None,
    run_context: RunContext | None,
) -> _DiagResultT:
    return _invoke_logged_diagnostic(
        event="classifier_call",
        invoke=invoke,
        fallback_error_diag=lambda exc, duration_ms: ClassifierCallDiagnostics(
            operation=operation,
            model=_adapter_model_name(classifier),
            input_summary=input_summary,
            choices={},
            duration_ms=duration_ms,
            error=ErrorDiagnostics.from_exception(exc, run_context=run_context),
        ),
        clock=clock,
        run_logger=run_logger,
        run_context=run_context,
    )


def call_geocoder(
    geocoder: Geocoder,
    query: str,
    *,
    clock: Callable[[], float] = time.perf_counter,
    run_logger: RunLogger | None = None,
    run_context: RunContext | None = None,
) -> GeocodeLookupResult:
    """Invoke ``geocoder`` via its diagnostic seam if supported, else wrap the basic result."""
    if isinstance(geocoder, DiagnosticGeocoder):
        res = geocoder.geocode_with_diagnostics(query)
    else:
        start = clock()
        location = geocoder.geocode(query)
        provider = getattr(geocoder, "provider_name", None)
        cleaned = query.strip()
        attempted = (provider,) if provider is not None and cleaned else ()
        duration_ms = elapsed_ms(start, clock)
        if location is None:
            res = GeocodeLookupResult.not_found(
                query=cleaned,
                duration_ms=duration_ms,
                attempted_providers=attempted,
            )
        else:
            res = GeocodeLookupResult.matched(
                location,
                query=cleaned,
                provider=provider,
                provider_role="primary" if provider is not None else None,
                cache_hit=False,
                duration_ms=duration_ms,
                attempted_providers=attempted,
            )
    emit_diagnostic_trace(run_logger, run_context, event="geocode", diagnostics=res.diagnostics)
    return res


def call_isochrone(
    provider: IsochroneProvider,
    *,
    point: GeoPoint,
    max_travel_minutes: int,
    transport_mode: TransportMode,
    destination_label: str = "",
    destination_query: str = "",
    clock: Callable[[], float] = time.perf_counter,
    run_logger: RunLogger | None = None,
    run_context: RunContext | None = None,
) -> IsochroneLookupResult:
    """Invoke ``provider`` via its diagnostic seam and enrich with destination metadata."""
    if isinstance(provider, DiagnosticIsochroneProvider):
        raw = provider.get_isochrone_with_diagnostics(
            point=point,
            max_travel_minutes=max_travel_minutes,
            transport_mode=transport_mode,
        )
        diag = raw.diagnostics
        enriched = replace(
            diag,
            destination_label=destination_label or diag.destination_label,
            destination_query=destination_query or diag.destination_query,
        )
        res = IsochroneLookupResult(geometry=raw.geometry, diagnostics=enriched)
    else:
        start = clock()
        geometry = provider.get_isochrone(
            point=point,
            max_travel_minutes=max_travel_minutes,
            transport_mode=transport_mode,
        )
        res = IsochroneLookupResult(
            geometry=geometry,
            diagnostics=IsochroneDiagnostics(
                destination_label=destination_label,
                destination_query=destination_query,
                max_travel_minutes=int(max_travel_minutes),
                transport_mode=transport_mode,
                cache_hit=False,
                geometry_summary=summarize_geojson(geometry),
                duration_ms=elapsed_ms(start, clock),
            ),
        )
    emit_diagnostic_trace(run_logger, run_context, event="isochrone", diagnostics=res.diagnostics)
    return res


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
    run_logger: RunLogger | None = None,
    run_context: RunContext | None = None,
) -> LLMCallResult[ConstraintUpdate]:
    """Parse constraints via the diagnostic LLM seam if supported."""

    def _invoke() -> LLMCallResult[ConstraintUpdate]:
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
                model=_adapter_model_name(llm),
                prompt_payload=None,
                raw_text=None,
                parsed_output=repr(update),
                dropped_fields=(),
                duration_ms=elapsed_ms(start, clock),
            ),
        )

    return _invoke_llm_logged(
        llm,
        operation="parse_constraints",
        invoke=_invoke,
        clock=clock,
        run_logger=run_logger,
        run_context=run_context,
    )


def call_llm_parse_relaxation_reply(
    llm: LLMClient,
    user_text: str,
    *,
    current_criteria: SearchCriteria,
    pending_relaxation: RelaxationAttempt | None,
    locked_actions: frozenset[RelaxationAction],
    clock: Callable[[], float] = time.perf_counter,
    run_logger: RunLogger | None = None,
    run_context: RunContext | None = None,
) -> LLMCallResult[RelaxationFeedback]:
    """Parse a relaxation reply via the diagnostic LLM seam if supported."""

    def _invoke() -> LLMCallResult[RelaxationFeedback]:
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
                model=_adapter_model_name(llm),
                prompt_payload=None,
                raw_text=None,
                parsed_output=repr(feedback),
                dropped_fields=(),
                duration_ms=elapsed_ms(start, clock),
            ),
        )

    return _invoke_llm_logged(
        llm,
        operation="parse_relaxation_reply",
        invoke=_invoke,
        clock=clock,
        run_logger=run_logger,
        run_context=run_context,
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
    run_logger: RunLogger | None = None,
    run_context: RunContext | None = None,
) -> LLMCallResult[str]:
    """Generate a prompt via the diagnostic LLM seam if supported."""

    def _invoke() -> LLMCallResult[str]:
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
                model=_adapter_model_name(llm),
                prompt_payload=None,
                raw_text=prompt,
                parsed_output=prompt,
                dropped_fields=(),
                duration_ms=elapsed_ms(start, clock),
            ),
        )

    return _invoke_llm_logged(
        llm,
        operation="generate_prompt",
        invoke=_invoke,
        clock=clock,
        run_logger=run_logger,
        run_context=run_context,
    )


def call_classifier_topic(
    classifier: Classifier,
    *,
    available_topics: Sequence[QuestionTopic],
    criteria: SearchCriteria,
    candidate_count: int,
    last_user_text: str | None = None,
    clock: Callable[[], float] = time.perf_counter,
    run_logger: RunLogger | None = None,
    run_context: RunContext | None = None,
) -> TopicClassificationResult:
    """Choose the next narrowing topic via the diagnostic classifier seam if supported."""
    input_summary = _classifier_input_summary(
        criteria=criteria,
        candidate_count=candidate_count,
        last_user_text=last_user_text,
    )

    def _invoke() -> TopicClassificationResult:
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
                model=_adapter_model_name(classifier),
                input_summary=input_summary,
                choices={
                    "next_topic": ClassificationChoiceDiagnostics(
                        question="next_topic",
                        choice=topic.value,
                        confidence=None,
                        probabilities={},
                    )
                },
                duration_ms=elapsed_ms(start, clock),
            ),
        )

    return _invoke_classifier_logged(
        classifier,
        operation="choose_next_topic",
        input_summary=input_summary,
        invoke=_invoke,
        clock=clock,
        run_logger=run_logger,
        run_context=run_context,
    )


def call_classifier_relaxation(
    classifier: Classifier,
    *,
    available_actions: Sequence[RelaxationAction],
    criteria: SearchCriteria,
    candidate_count: int,
    last_user_text: str | None = None,
    clock: Callable[[], float] = time.perf_counter,
    run_logger: RunLogger | None = None,
    run_context: RunContext | None = None,
) -> RelaxationClassificationResult:
    """Choose a relaxation action/mode via the diagnostic classifier seam if supported."""
    input_summary = _classifier_input_summary(
        criteria=criteria,
        candidate_count=candidate_count,
        last_user_text=last_user_text,
    )

    def _invoke() -> RelaxationClassificationResult:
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
                model=_adapter_model_name(classifier),
                input_summary=input_summary,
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
                duration_ms=elapsed_ms(start, clock),
            ),
        )

    return _invoke_classifier_logged(
        classifier,
        operation="choose_relaxation",
        input_summary=input_summary,
        invoke=_invoke,
        clock=clock,
        run_logger=run_logger,
        run_context=run_context,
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
    cand_key = candidate_key(candidate)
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
                candidate_key=cand_key,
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
            model=_adapter_model_name(assessor),
            duration_ms=elapsed_ms(start, clock),
            run_id=run_context.run_id if run_context is not None else None,
            step_number=run_context.step_number if run_context is not None else None,
            candidate_key=cand_key,
        ),
    )


def call_live_listing_provider(
    provider: LiveListingProvider,
    candidate: Candidate,
    *,
    force_refresh: bool = False,
    run_context: RunContext | None = None,
    clock: Callable[[], float] = time.perf_counter,
) -> LiveListingLookupResult:
    """Fetch live listings via the diagnostic provider seam if supported."""
    cand_key = candidate_key(candidate)
    if isinstance(provider, DiagnosticLiveListingProvider):
        res = provider.fetch_listings_with_diagnostics(
            candidate,
            force_refresh=force_refresh,
        )
        diag = res.diagnostics
        return LiveListingLookupResult(
            result=res.result,
            diagnostics=replace(
                diag,
                run_id=run_context.run_id if run_context is not None else diag.run_id,
                step_number=(
                    run_context.step_number if run_context is not None else diag.step_number
                ),
                candidate_key=cand_key,
            ),
        )

    start = clock()
    fetch_res = provider.fetch_listings(candidate, force_refresh=force_refresh)
    complex_id = next(
        (item.complex_id for item in fetch_res.listings if item.complex_id),
        None,
    )
    return LiveListingLookupResult(
        result=fetch_res,
        diagnostics=LiveListingDiagnostics(
            cache_hit=fetch_res.cache_hit,
            outcome=fetch_res.status,
            force_refresh=force_refresh,
            total_fetched_count=len(fetch_res.listings),
            complex_id=complex_id,
            fetched_at=fetch_res.fetched_at,
            duration_ms=elapsed_ms(start, clock),
            run_id=run_context.run_id if run_context is not None else None,
            step_number=run_context.step_number if run_context is not None else None,
            candidate_key=cand_key,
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
