"""Concurrent background constraint-relaxation runner for sparse (``tooFew``) results."""

from __future__ import annotations

import itertools
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass

from optihome.app._diagnostics import (
    DiagnosticSearchRunner,
    SearchRunner,
    call_classifier_relaxation,
    run_search_with_context,
    trace_cancellation_guard,
)
from optihome.app.run_logger import RunLogger
from optihome.domain import (
    MIN_CANDIDATES,
    ClassifierCallDiagnostics,
    ErrorDiagnostics,
    RelaxationAction,
    RelaxationAttempt,
    RelaxationMode,
    RunContext,
    SearchCriteria,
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
                criteria=criteria,
                original_result=original_result,
                locked_actions=locked_actions,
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

    def _run_job(
        self,
        *,
        criteria: SearchCriteria,
        original_result: SearchResult,
        locked_actions: frozenset[RelaxationAction],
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
        descriptions: list[str] = []
        classifier_calls: list[ClassifierCallDiagnostics] = []
        chosen_mode: RelaxationMode | None = None

        try:
            with trace_cancellation_guard(cancel_event):
                for _ in range(self._max_steps):
                    if cancel_event.is_set():
                        return RelaxationJobResult(
                            cancelled=True,
                            run_id=run_id,
                            step_number=step_number,
                            classifier_calls=tuple(classifier_calls),
                            duration_ms=max(0.0, (self._clock() - start) * 1000.0),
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
                        candidate_count=len(working_result.candidates),
                        last_user_text=last_user_text,
                        clock=self._clock,
                        run_logger=self._run_logger,
                        run_context=run_context,
                    )
                    classifier_calls.append(classification.diagnostics)
                    decision = classification.decision
                    if cancel_event.is_set():
                        return RelaxationJobResult(
                            cancelled=True,
                            run_id=run_id,
                            step_number=step_number,
                            classifier_calls=tuple(classifier_calls),
                            duration_ms=max(0.0, (self._clock() - start) * 1000.0),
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

                    if len(working_result.candidates) >= MIN_CANDIDATES:
                        break
        except Exception as exc:  # noqa: BLE001 - capture any worker exception into ErrorDiagnostics
            if isinstance(exc, ClassificationError) and exc.diagnostics is not None:
                classifier_calls.append(exc.diagnostics)
            error_diag = ErrorDiagnostics.from_exception(exc, run_context=run_context)
            return RelaxationJobResult(
                error=str(exc) or type(exc).__name__,
                run_id=run_id,
                step_number=step_number,
                classifier_calls=tuple(classifier_calls),
                error_diagnostics=error_diag,
                duration_ms=max(0.0, (self._clock() - start) * 1000.0),
            )

        duration_ms = max(0.0, (self._clock() - start) * 1000.0)
        if cancel_event.is_set() or not applied or chosen_mode is None:
            return RelaxationJobResult(
                cancelled=cancel_event.is_set(),
                run_id=run_id,
                step_number=step_number,
                classifier_calls=tuple(classifier_calls),
                duration_ms=duration_ms,
            )

        attempt = RelaxationAttempt(
            original_criteria=criteria,
            relaxed_criteria=working_criteria,
            actions_applied=tuple(applied),
            descriptions=tuple(descriptions),
            mode=chosen_mode,
            result=working_result,
            original_count=original_count,
            additional_candidates=max(0, len(working_result.candidates) - original_count),
            run_id=run_id,
            step_number=step_number,
            classifier_calls=tuple(classifier_calls),
            duration_ms=duration_ms,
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
