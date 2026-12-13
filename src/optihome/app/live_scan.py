"""Non-blocking background live-listing scan runner with progressive snapshots."""

from __future__ import annotations

import itertools
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from enum import StrEnum
from typing import assert_never

from optihome.app._diagnostics import (
    call_live_listing_provider,
    elapsed_ms,
    emit_trace_event,
    trace_cancellation_guard,
)
from optihome.app.run_logger import RunLogger
from optihome.domain import (
    LIVE_SCAN_CAP,
    MAX_CANDIDATES,
    Candidate,
    CandidateKey,
    LiveCheckStatus,
    LiveListingsState,
    LiveListingsStatus,
    LiveVerificationResult,
    RunContext,
    SearchCriteria,
    apply_on_demand_live_check,
    candidate_key,
    filter_live_listings,
)
from optihome.ports import LiveListingError, LiveListingProvider


class LiveScanStatus(StrEnum):
    """Lifecycle status of the background live-listing scan for the current search."""

    IDLE = "idle"
    RUNNING = "running"
    COMPLETED = "completed"


@dataclass(frozen=True, slots=True)
class LiveScanSnapshot:
    """Immutable point-in-time snapshot published by ``BackgroundLiveScanRunner``."""

    job_id: int
    revision: int
    verification: LiveVerificationResult
    listings_by_candidate: dict[CandidateKey, LiveListingsState]
    is_complete: bool


def check_candidate_live_listings(
    provider: LiveListingProvider,
    candidate: Candidate,
    criteria: SearchCriteria,
    *,
    force_refresh: bool = False,
    run_context: RunContext | None = None,
    clock: Callable[[], float] = time.perf_counter,
) -> tuple[LiveCheckStatus, LiveListingsState | None]:
    """Check one candidate against live listings and return ``(status, state)``.

    Returns ``(LiveCheckStatus.NO_LISTINGS, None)`` when the complex has no matching
    active listings, ``(LiveCheckStatus.LOOKUP_FAILED, FAILED state)`` on transient
    provider errors, and ``(LiveCheckStatus.LIVE, READY state)`` when at least one
    matching listing is active.
    """
    try:
        lookup = call_live_listing_provider(
            provider,
            candidate,
            force_refresh=force_refresh,
            run_context=run_context,
            clock=clock,
        )
    except LiveListingError as exc:
        error_text = str(exc).strip() or type(exc).__name__
        return (
            LiveCheckStatus.LOOKUP_FAILED,
            LiveListingsState(
                status=LiveListingsStatus.FAILED,
                error=error_text,
            ),
        )

    fetch = lookup.result
    if fetch.status is LiveListingsStatus.UNAVAILABLE:
        return LiveCheckStatus.NO_LISTINGS, None

    filtered = filter_live_listings(fetch.listings, criteria=criteria)
    if not filtered:
        return LiveCheckStatus.NO_LISTINGS, None

    return (
        LiveCheckStatus.LIVE,
        LiveListingsState(
            status=LiveListingsStatus.READY,
            listings=filtered,
            total_cached_count=len(fetch.listings),
            fetched_at=fetch.fetched_at,
            cache_hit=fetch.cache_hit,
        ),
    )


@dataclass
class _LiveScanJob:
    job_id: int
    future: Future[None]
    cancel_event: threading.Event
    snapshot: LiveScanSnapshot
    on_demand_overrides: dict[CandidateKey, tuple[Candidate, LiveCheckStatus, LiveListingsState | None]]


class BackgroundLiveScanRunner:
    """Runs live-listing verification off the UI thread with progressive snapshots."""

    def __init__(
        self,
        provider: LiveListingProvider,
        *,
        target_verified: int = MAX_CANDIDATES,
        scan_cap: int = LIVE_SCAN_CAP,
        max_workers: int = 2,
        clock: Callable[[], float] = time.perf_counter,
        run_logger: RunLogger | None = None,
    ) -> None:
        if target_verified < 0:
            raise ValueError("target_verified must be non-negative.")
        if scan_cap < 0:
            raise ValueError("scan_cap must be non-negative.")
        self._provider = provider
        self._target_verified = target_verified
        self._scan_cap = scan_cap
        self._clock = clock
        self._run_logger = run_logger
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="optihome-live-scan",
        )
        self._job_ids = itertools.count(1)
        self._jobs: dict[int, _LiveScanJob] = {}
        self._jobs_lock = threading.Lock()
        self._is_shutdown = False

    @property
    def target_verified(self) -> int:
        return self._target_verified

    @property
    def scan_cap(self) -> int:
        return self._scan_cap

    def start(
        self,
        candidates: Sequence[Candidate],
        criteria: SearchCriteria,
        *,
        target_verified: int | None = None,
        scan_cap: int | None = None,
        run_context: RunContext | None = None,
    ) -> int | None:
        """Start a background live scan for ``candidates`` and return its ``job_id``."""
        cand_tuple = tuple(candidates)
        target = self._target_verified if target_verified is None else target_verified
        cap = self._scan_cap if scan_cap is None else scan_cap
        if target < 0:
            raise ValueError("target_verified must be non-negative.")
        if cap < 0:
            raise ValueError("scan_cap must be non-negative.")
        if not cand_tuple or target == 0 or cap == 0:
            return None

        cancel_event = threading.Event()
        with self._jobs_lock:
            if self._is_shutdown:
                return None
            job_id = next(self._job_ids)
            initial_snapshot = LiveScanSnapshot(
                job_id=job_id,
                revision=0,
                verification=LiveVerificationResult(unchecked=cand_tuple),
                listings_by_candidate={},
                is_complete=False,
            )
            future = self._executor.submit(
                self._run_job,
                job_id,
                cand_tuple,
                criteria,
                target,
                cap,
                cancel_event,
                run_context,
            )
            self._jobs[job_id] = _LiveScanJob(
                job_id=job_id,
                future=future,
                cancel_event=cancel_event,
                snapshot=initial_snapshot,
                on_demand_overrides={},
            )
        return job_id

    def record_on_demand_check(
        self,
        job_id: int | None,
        candidate: Candidate,
        status: LiveCheckStatus,
        listing_state: LiveListingsState | None = None,
    ) -> None:
        """Record a user-triggered check so subsequent mid-scan snapshots preserve it."""
        if job_id is None:
            return
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job is None or job.cancel_event.is_set():
                return
            job.on_demand_overrides[candidate_key(candidate)] = (candidate, status, listing_state)

    def poll(
        self,
        job_id: int,
        *,
        since_revision: int = -1,
    ) -> LiveScanSnapshot | None:
        """Return the latest snapshot if newer than ``since_revision``, popping completed jobs."""
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            snap = job.snapshot
            if snap.is_complete:
                self._jobs.pop(job_id, None)
                return snap
            if snap.revision <= since_revision:
                return None
            return snap

    def cancel(self, job_id: int | None) -> None:
        """Cooperatively cancel ``job_id`` and discard any further snapshots."""
        if job_id is None:
            return
        with self._jobs_lock:
            job = self._jobs.pop(job_id, None)
        if job is not None:
            job.cancel_event.set()
            job.future.cancel()

    def shutdown(self, *, wait: bool = False) -> None:
        """Cancel all active scan jobs and shut down the worker pool."""
        with self._jobs_lock:
            self._is_shutdown = True
            jobs = list(self._jobs.values())
            self._jobs.clear()
        for job in jobs:
            job.cancel_event.set()
            job.future.cancel()
        self._executor.shutdown(wait=wait, cancel_futures=True)

    def _publish(self, job_id: int, snapshot: LiveScanSnapshot) -> bool:
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job is None or job.cancel_event.is_set():
                return False
            if job.on_demand_overrides:
                verification = snapshot.verification
                listings = dict(snapshot.listings_by_candidate)
                for cand_key, (cand, status, lstate) in job.on_demand_overrides.items():
                    verification = apply_on_demand_live_check(verification, cand, status)
                    if status is LiveCheckStatus.NO_LISTINGS:
                        listings.pop(cand_key, None)
                    elif lstate is not None:
                        listings[cand_key] = lstate
                snapshot = LiveScanSnapshot(
                    job_id=snapshot.job_id,
                    revision=snapshot.revision,
                    verification=verification,
                    listings_by_candidate=listings,
                    is_complete=snapshot.is_complete,
                )
            job.snapshot = snapshot
            return True

    def _run_job(
        self,
        job_id: int,
        candidates: tuple[Candidate, ...],
        criteria: SearchCriteria,
        target_verified: int,
        scan_cap: int,
        cancel_event: threading.Event,
        run_context: RunContext | None,
    ) -> None:
        with trace_cancellation_guard(cancel_event):
            start = self._clock()
            verified: list[Candidate] = []
            unverified: list[Candidate] = []
            listings_by_candidate: dict[CandidateKey, LiveListingsState] = {}
            scanned = 0
            revision = 0
            total = len(candidates)

            completed_published = False
            try:
                for idx, cand in enumerate(candidates):
                    if cancel_event.is_set():
                        return
                    if len(verified) >= target_verified or scanned >= scan_cap:
                        break

                    status, listing_state = check_candidate_live_listings(
                        self._provider,
                        cand,
                        criteria,
                        run_context=run_context,
                        clock=self._clock,
                    )
                    if cancel_event.is_set():
                        return

                    scanned += 1
                    if status is LiveCheckStatus.LIVE:
                        verified.append(cand)
                        if listing_state is not None:
                            listings_by_candidate[candidate_key(cand)] = listing_state
                    elif status is LiveCheckStatus.LOOKUP_FAILED:
                        unverified.append(cand)
                        if listing_state is not None:
                            listings_by_candidate[candidate_key(cand)] = listing_state
                    elif status is LiveCheckStatus.NO_LISTINGS:
                        pass
                    else:
                        assert_never(status)

                    remaining_unchecked = candidates[idx + 1 :]
                    reached_stop = (
                        len(verified) >= target_verified
                        or scanned >= scan_cap
                        or idx + 1 >= total
                    )
                    revision += 1
                    snap = LiveScanSnapshot(
                        job_id=job_id,
                        revision=revision,
                        verification=LiveVerificationResult(
                            verified=tuple(verified),
                            unverified=tuple(unverified),
                            unchecked=remaining_unchecked,
                            scanned_count=scanned,
                        ),
                        listings_by_candidate=dict(listings_by_candidate),
                        is_complete=reached_stop,
                    )
                    if not self._publish(job_id, snap):
                        return
                    if reached_stop:
                        completed_published = True
                        self._emit_completion_trace(run_context, start, snap.verification)
                        return
            finally:
                if not completed_published and not cancel_event.is_set():
                    revision += 1
                    final_verification = LiveVerificationResult(
                        verified=tuple(verified),
                        unverified=tuple(unverified),
                        unchecked=candidates[scanned:],
                        scanned_count=scanned,
                    )
                    final_snap = LiveScanSnapshot(
                        job_id=job_id,
                        revision=revision,
                        verification=final_verification,
                        listings_by_candidate=dict(listings_by_candidate),
                        is_complete=True,
                    )
                    if self._publish(job_id, final_snap):
                        self._emit_completion_trace(run_context, start, final_verification)

    def _emit_completion_trace(
        self,
        run_context: RunContext | None,
        start: float,
        verification: LiveVerificationResult,
    ) -> None:
        emit_trace_event(
            self._run_logger,
            run_context,
            event="live_verification_completed",
            payload={
                "scanned_count": verification.scanned_count,
                "verified_count": len(verification.verified),
                "unverified_count": len(verification.unverified),
                "unchecked_count": len(verification.unchecked),
                "dropped_count": (
                    verification.scanned_count
                    - len(verification.verified)
                    - len(verification.unverified)
                ),
            },
            duration_ms=elapsed_ms(start, self._clock),
        )
