"""Concurrent background constraint-relaxation runner for sparse (``tooFew``) results."""

from __future__ import annotations

import itertools
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass

from optihome.app._diagnostics import (
    DiagnosticSearchRunner,
    SearchRunner,
    call_classifier_relaxation,
    elapsed_ms,
    emit_trace_event,
    run_search_with_context,
    trace_cancellation_guard,
)
from optihome.app.run_logger import RunLogger
from optihome.domain import (
    ClassifierCallDiagnostics,
    ErrorDiagnostics,
    RelaxationAction,
    RelaxationAttempt,
    RelaxationDecision,
    RelaxationMode,
    RunContext,
    SearchCriteria,
    SearchOutcome,
    SearchResult,
    applicable_relaxation_actions,
    apply_relaxation_action,
)
from optihome.ports import ClassificationError, Classifier

__all__ = [
    "BackgroundRelaxationRunner",
    "DiagnosticSearchRunner",
    "RelaxationJobResult",
    "SearchRunner",
]


@dataclass(frozen=True, slots=True)
class RelaxationJobResult:
    """Outcome of a completed background relaxation job."""

    attempt: RelaxationAttempt | None = None
    error: str | None = None
    cancelled: bool = False
    run_id: str | None = None
    step_number: int | None = None
    classifier_calls: tuple[ClassifierCallDiagnostics, ...] = ()
    error_diagnostics: ErrorDiagnostics | None = None
    duration_ms: float | None = None


class _RelaxationJob:
    """Internal handle for an in-flight background constraint-relaxation task."""

    def __init__(
        self,
        *,
        job_id: int,
        future: Future[RelaxationJobResult],
        cancel_event: threading.Event,
        run_context: RunContext | None = None,
    ) -> None:
        self.job_id = job_id
        self._future = future
        self._cancel_event = cancel_event
        self._run_context = run_context

    def is_done(self) -> bool:
        return self._future.done()

    def cancel(self) -> None:
        self._cancel_event.set()
        self._future.cancel()

    def result(self) -> RelaxationJobResult:
        if self._future.cancelled():
            return RelaxationJobResult(
                cancelled=True,
                run_id=self._run_context.run_id if self._run_context is not None else None,
                step_number=(
                    self._run_context.step_number if self._run_context is not None else None
                ),
            )
        return self._future.result()


def _has_completed_live_verification(result: SearchResult) -> bool:
    lv = result.live_verification
    return lv is not None and (lv.scanned_count > 0 or not lv.unchecked)


def _effective_candidate_count(result: SearchResult) -> int:
    """Return verified count when completed live verification caused ``TOO_FEW``, else pool length."""
    if result.outcome is SearchOutcome.TOO_FEW and _has_completed_live_verification(result):
        assert result.live_verification is not None
        return len(result.live_verification.verified)
    return len(result.candidates)


def _compute_additional_candidates(
    original: SearchResult,
    updated: SearchResult,
) -> int:
    """Compute non-negative improvement across remaining pool and live-verified counts."""
    pool_delta = len(updated.candidates) - len(original.candidates)
    if _has_completed_live_verification(original) and updated.live_verification is not None:
        assert original.live_verification is not None
        verified_delta = len(updated.live_verification.verified) - len(
            original.live_verification.verified
        )
        return max(0, pool_delta, verified_delta)
    return max(0, pool_delta)


class BackgroundRelaxationRunner:
    """Runs Jev-guided constraint relaxation concurrently in a background thread pool."""

    def __init__(
        self,
        *,
        search_service: SearchRunner,
        classifier: Classifier,
        max_workers: int = 2,
        max_steps: int = 2,
        clock: Callable[[], float] = time.perf_counter,
        run_logger: RunLogger | None = None,
    ) -> None:
        self._search_service = search_service
        self._classifier = classifier
        self._max_steps = max(1, max_steps)
        self._clock = clock
        self._run_logger = run_logger
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="optihome-relax",
        )
        self._id_counter = itertools.count(1)
        self._jobs: dict[int, _RelaxationJob] = {}
        self._jobs_lock = threading.Lock()
        self._is_shutdown = False

    def start(
        self,
        *,
        criteria: SearchCriteria,
        original_result: SearchResult,
        locked_actions: frozenset[RelaxationAction] = frozenset(),
        last_user_text: str | None = None,
        run_context: RunContext | None = None,
    ) -> int | None:
        """Launch a non-blocking background relaxation job and return its ``job_id``, or ``None``."""
        empty_intersection = original_result.required_intersection_geojson is None
        initial_actions = applicable_relaxation_actions(
            criteria,
            locked_actions=locked_actions,
            empty_required_intersection=empty_intersection,
        )
        if not initial_actions:
            return None

        cancel_event = threading.Event()
        with self._jobs_lock:
            if self._is_shutdown:
                raise RuntimeError("BackgroundRelaxationRunner has been shut down.")
            job_id = next(self._id_counter)
            future = self._executor.submit(
                self._run_job,
                job_id=job_id,
                criteria=criteria,
                original_result=original_result,
                locked_actions=locked_actions,
                initial_actions=initial_actions,
                last_user_text=last_user_text,
                cancel_event=cancel_event,
                run_context=run_context,
            )
            self._jobs[job_id] = _RelaxationJob(
                job_id=job_id,
                future=future,
                cancel_event=cancel_event,
                run_context=run_context,
            )
        return job_id

    def poll(self, job_id: int) -> RelaxationJobResult | None:
        """Return the completed ``RelaxationJobResult`` for ``job_id``, or ``None`` if not ready."""
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job is None or not job.is_done():
                return None
            self._jobs.pop(job_id, None)
        return job.result()

    def cancel(self, job_id: int | None) -> None:
        """Cancel and remove an in-flight background job by ``job_id``."""
        if job_id is None:
            return
        with self._jobs_lock:
            job = self._jobs.pop(job_id, None)
        if job is not None:
            job.cancel()

    def _emit_completed(
        self,
        *,
        job_id: int,
        run_context: RunContext | None,
        status: str,
        duration_ms: float,
        original_count: int,
        applied: Sequence[RelaxationAction],
        decisions: Sequence[RelaxationDecision],
        descriptions: Sequence[str],
        mode: RelaxationMode | None,
        result: SearchResult | None = None,
        additional_candidates_override: int | None = None,
        relaxed_criteria: SearchCriteria | None = None,
        error: ErrorDiagnostics | None = None,
    ) -> None:
        if result is not None:
            count = len(result.candidates)
            candidate_count: int | None = count
            additional_candidates: int | None = (
                additional_candidates_override
                if additional_candidates_override is not None
                else max(0, count - original_count)
            )
            outcome: SearchOutcome | None = result.outcome
        elif status == "no_actions":
            candidate_count = original_count
            additional_candidates = 0
            outcome = None
        else:
            candidate_count = None
            additional_candidates = None
            outcome = None

        emit_trace_event(
            self._run_logger,
            run_context,
            event="relaxation_completed",
            payload={
                "job_id": job_id,
                "worker_thread": threading.current_thread().name,
                "status": status,
                "actions_applied": tuple(applied),
                "decisions": tuple(decisions),
                "mode": mode,
                "descriptions": tuple(descriptions),
                "original_candidate_count": original_count,
                "candidate_count": candidate_count,
                "additional_candidates": additional_candidates,
                "outcome": outcome,
                "relaxed_criteria": relaxed_criteria,
                "error": error,
            },
            duration_ms=duration_ms,
        )

    def _run_job(
        self,
        *,
        job_id: int,
        criteria: SearchCriteria,
        original_result: SearchResult,
        locked_actions: frozenset[RelaxationAction],
        initial_actions: tuple[RelaxationAction, ...],
        last_user_text: str | None,
        cancel_event: threading.Event,
        run_context: RunContext | None = None,
    ) -> RelaxationJobResult:
        start = self._clock()
        run_id = run_context.run_id if run_context is not None else None
        step_number = run_context.step_number if run_context is not None else None
        original_count = len(original_result.candidates)
        working_criteria = criteria
        working_result = original_result
        applied: list[RelaxationAction] = []
        decisions: list[RelaxationDecision] = []
        descriptions: list[str] = []
        classifier_calls: list[ClassifierCallDiagnostics] = []
        chosen_mode: RelaxationMode | None = None

        with trace_cancellation_guard(cancel_event):
            if cancel_event.is_set():
                return RelaxationJobResult(
                    cancelled=True,
                    run_id=run_id,
                    step_number=step_number,
                    duration_ms=elapsed_ms(start, self._clock),
                )

            emit_trace_event(
                self._run_logger,
                run_context,
                event="relaxation_started",
                payload={
                    "job_id": job_id,
                    "worker_thread": threading.current_thread().name,
                    "original_candidate_count": original_count,
                    "available_actions": initial_actions,
                    "locked_actions": locked_actions,
                    "max_steps": self._max_steps,
                    "criteria": criteria,
                    "last_user_text": last_user_text,
                },
                duration_ms=None,
            )

            try:
                for _ in range(self._max_steps):
                    if cancel_event.is_set():
                        return RelaxationJobResult(
                            cancelled=True,
                            run_id=run_id,
                            step_number=step_number,
                            classifier_calls=tuple(classifier_calls),
                            duration_ms=elapsed_ms(start, self._clock),
                        )

                    empty_intersection = working_result.required_intersection_geojson is None
                    available = applicable_relaxation_actions(
                        working_criteria,
                        locked_actions=locked_actions | frozenset(applied),
                        empty_required_intersection=empty_intersection,
                    )
                    if not available:
                        break

                    classification = call_classifier_relaxation(
                        self._classifier,
                        available_actions=available,
                        criteria=working_criteria,
                        candidate_count=_effective_candidate_count(working_result),
                        last_user_text=last_user_text,
                        clock=self._clock,
                        run_logger=self._run_logger,
                        run_context=run_context,
                    )
                    classifier_calls.append(classification.diagnostics)
                    decision = classification.decision
                    decisions.append(decision)
                    if cancel_event.is_set():
                        return RelaxationJobResult(
                            cancelled=True,
                            run_id=run_id,
                            step_number=step_number,
                            classifier_calls=tuple(classifier_calls),
                            duration_ms=elapsed_ms(start, self._clock),
                        )

                    # PROPOSE is stricter than AUTO_APPLY: if any step asks for confirmation,
                    # the overall attempt must be proposed rather than silently auto-applied.
                    if chosen_mode is None or decision.mode is RelaxationMode.PROPOSE:
                        chosen_mode = decision.mode

                    working_criteria, desc = apply_relaxation_action(
                        working_criteria,
                        decision.action,
                    )
                    working_result = run_search_with_context(
                        self._search_service,
                        working_criteria,
                        run_context=run_context,
                    )
                    applied.append(decision.action)
                    descriptions.append(desc)

                    if working_result.outcome is not SearchOutcome.TOO_FEW:
                        break
            except Exception as exc:  # noqa: BLE001 - capture any worker exception into ErrorDiagnostics
                duration_ms = elapsed_ms(start, self._clock)
                if isinstance(exc, ClassificationError) and exc.diagnostics is not None:
                    classifier_calls.append(exc.diagnostics)
                error_diag = ErrorDiagnostics.from_exception(exc, run_context=run_context)
                self._emit_completed(
                    job_id=job_id,
                    run_context=run_context,
                    status="error",
                    duration_ms=duration_ms,
                    original_count=original_count,
                    applied=applied,
                    decisions=decisions,
                    descriptions=descriptions,
                    mode=chosen_mode,
                    error=error_diag,
                )
                return RelaxationJobResult(
                    error=str(exc) or type(exc).__name__,
                    run_id=run_id,
                    step_number=step_number,
                    classifier_calls=tuple(classifier_calls),
                    error_diagnostics=error_diag,
                    duration_ms=duration_ms,
                )

            duration_ms = elapsed_ms(start, self._clock)
            if cancel_event.is_set():
                return RelaxationJobResult(
                    cancelled=True,
                    run_id=run_id,
                    step_number=step_number,
                    classifier_calls=tuple(classifier_calls),
                    duration_ms=duration_ms,
                )
            if not applied or chosen_mode is None:
                self._emit_completed(
                    job_id=job_id,
                    run_context=run_context,
                    status="no_actions",
                    duration_ms=duration_ms,
                    original_count=original_count,
                    applied=applied,
                    decisions=decisions,
                    descriptions=descriptions,
                    mode=chosen_mode,
                    result=working_result,
                )
                return RelaxationJobResult(
                    cancelled=False,
                    run_id=run_id,
                    step_number=step_number,
                    classifier_calls=tuple(classifier_calls),
                    duration_ms=duration_ms,
                )

            additional = _compute_additional_candidates(original_result, working_result)
            attempt = RelaxationAttempt(
                original_criteria=criteria,
                relaxed_criteria=working_criteria,
                actions_applied=tuple(applied),
                descriptions=tuple(descriptions),
                mode=chosen_mode,
                result=working_result,
                original_count=original_count,
                additional_candidates=additional,
                run_id=run_id,
                step_number=step_number,
                classifier_calls=tuple(classifier_calls),
                duration_ms=duration_ms,
            )
            self._emit_completed(
                job_id=job_id,
                run_context=run_context,
                status="ok",
                duration_ms=duration_ms,
                original_count=original_count,
                applied=applied,
                decisions=decisions,
                descriptions=descriptions,
                mode=chosen_mode,
                result=working_result,
                additional_candidates_override=additional,
                relaxed_criteria=working_criteria,
            )
            return RelaxationJobResult(
                attempt=attempt,
                run_id=run_id,
                step_number=step_number,
                classifier_calls=tuple(classifier_calls),
                duration_ms=duration_ms,
            )

    def shutdown(self, *, wait: bool = False) -> None:
        """Cancel tracked relaxation jobs and shut down the underlying thread pool."""
        with self._jobs_lock:
            self._is_shutdown = True
            jobs = list(self._jobs.values())
            self._jobs.clear()
        for job in jobs:
            job.cancel()
        self._executor.shutdown(wait=wait, cancel_futures=True)
