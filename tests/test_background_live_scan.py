"""Tests for non-blocking ``BackgroundLiveScanRunner`` progressive live-listing scans."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from optihome.app.live_scan import BackgroundLiveScanRunner, LiveScanSnapshot
from optihome.domain import (
    LIVE_SCAN_CAP,
    MAX_CANDIDATES,
    Budget,
    Candidate,
    Deal,
    HousingType,
    LiveListing,
    LiveListingFetchResult,
    LiveListingsStatus,
    Precision,
    SearchCriteria,
    candidate_key,
)
from optihome.ports import LiveListingError, LiveListingProvider


def _cand(location_id: int) -> Candidate:
    return Candidate(
        location_id=location_id,
        housing_type=HousingType.APARTMENT,
        deal=Deal.JEONSE,
        precision=Precision.JIBUN,
        transaction_count=1,
        lat=37.5,
        lon=127.0,
        address=f"서울특별시 강남구 역삼동 {location_id}",
        building_name=f"단지{location_id}",
        latest_amount_manwon=30_000,
        latest_monthly_rent_manwon=0,
        latest_floor_space=59.0,
        latest_contract_date="2026-10-15",
    )


def _listing(location_id: int) -> LiveListing:
    return LiveListing(
        article_id=f"art-{location_id}",
        housing_type=HousingType.APARTMENT,
        deal=Deal.JEONSE,
        amount_manwon=30_000,
        monthly_rent_manwon=0,
        floor_space_m2=59.0,
        floor_info="5/15",
        building_name=f"단지{location_id}",
        listing_url=f"https://example.com/{location_id}",
    )


class _ScriptedProvider(LiveListingProvider):
    """Thread-safe scripted provider for testing progressive scans and cancellation."""

    def __init__(
        self,
        handler: Callable[[Candidate], LiveListingFetchResult],
    ) -> None:
        self._handler = handler
        self.called_ids: list[int] = []
        self._lock = threading.Lock()

    def get_cached_listings(self, candidate: Candidate) -> LiveListingFetchResult | None:
        return None

    def fetch_listings(
        self,
        candidate: Candidate,
        *,
        force_refresh: bool = False,
    ) -> LiveListingFetchResult:
        with self._lock:
            self.called_ids.append(candidate.location_id)
        return self._handler(candidate)


def _wait_for_completion(
    runner: BackgroundLiveScanRunner,
    job_id: int,
    *,
    timeout: float = 3.0,
) -> list[LiveScanSnapshot]:
    snapshots: list[LiveScanSnapshot] = []
    rev = -1
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        snap = runner.poll(job_id, since_revision=rev)
        if snap is not None:
            snapshots.append(snap)
            rev = snap.revision
            if snap.is_complete:
                return snapshots
        time.sleep(0.01)
    raise TimeoutError(f"Live scan job {job_id} did not complete within {timeout}s")


def test_background_live_scan_streams_progressively_and_stops_at_target_verified() -> None:
    gate = threading.Event()
    first_seen = threading.Event()

    def handle(cand: Candidate) -> LiveListingFetchResult:
        if cand.location_id == 1:
            return LiveListingFetchResult(
                status=LiveListingsStatus.READY,
                listings=(_listing(1),),
            )
        if cand.location_id == 2:
            first_seen.set()
            gate.wait(timeout=2.0)
            return LiveListingFetchResult(
                status=LiveListingsStatus.UNAVAILABLE,
                listings=(),
            )
        return LiveListingFetchResult(
            status=LiveListingsStatus.READY,
            listings=(_listing(cand.location_id),),
        )

    provider = _ScriptedProvider(handle)
    runner = BackgroundLiveScanRunner(provider, target_verified=3, scan_cap=10)
    try:
        candidates = [_cand(i) for i in range(1, 10)]
        criteria = SearchCriteria(
            commute_constraints=(),
            deals=(Deal.JEONSE,),
            budget=Budget(),
        )

        job_id = runner.start(candidates, criteria)
        assert job_id is not None
        assert first_seen.wait(timeout=2.0)

        # Mid-scan poll must already see candidate #1 verified while #2 is still blocked
        mid = runner.poll(job_id, since_revision=0)
        assert mid is not None
        assert not mid.is_complete
        assert [c.location_id for c in mid.verification.verified] == [1]
        assert mid.verification.scanned_count == 1
        assert candidate_key(_cand(1)) in mid.listings_by_candidate

        gate.set()
        rest = _wait_for_completion(runner, job_id)
        final = rest[-1]
        assert final.is_complete
        assert [c.location_id for c in final.verification.verified] == [1, 3, 4]
        assert final.verification.scanned_count == 4
        assert [c.location_id for c in final.verification.unchecked] == [5, 6, 7, 8, 9]
        # Completed job is popped; subsequent poll returns None
        assert runner.poll(job_id) is None
    finally:
        gate.set()
        runner.shutdown(wait=True)


def test_background_live_scan_defaults_to_target_10_and_cap_50() -> None:
    def handle(cand: Candidate) -> LiveListingFetchResult:
        if cand.location_id % 6 == 0:
            raise LiveListingError("transient timeout")
        if cand.location_id % 2 == 0:
            return LiveListingFetchResult(status=LiveListingsStatus.UNAVAILABLE, listings=())
        return LiveListingFetchResult(
            status=LiveListingsStatus.READY,
            listings=(_listing(cand.location_id),),
        )

    provider = _ScriptedProvider(handle)
    runner = BackgroundLiveScanRunner(provider)
    try:
        assert runner.target_verified == MAX_CANDIDATES
        assert runner.scan_cap == LIVE_SCAN_CAP
        candidates = [_cand(i) for i in range(1, 70)]
        job_id = runner.start(candidates, SearchCriteria(commute_constraints=(), budget=Budget()))
        assert job_id is not None

        snapshots = _wait_for_completion(runner, job_id)
        final = snapshots[-1]
        assert len(final.verification.verified) == 10
        assert final.verification.scanned_count <= 50
        assert final.verification.scanned_count + len(final.verification.unchecked) == 69
    finally:
        runner.shutdown(wait=True)


def test_background_live_scan_respects_scan_cap_and_cancellation() -> None:
    started_second = threading.Event()
    release_second = threading.Event()

    def handle(cand: Candidate) -> LiveListingFetchResult:
        if cand.location_id == 2:
            started_second.set()
            release_second.wait(timeout=2.0)
        return LiveListingFetchResult(status=LiveListingsStatus.UNAVAILABLE, listings=())

    provider = _ScriptedProvider(handle)
    runner = BackgroundLiveScanRunner(provider, target_verified=10, scan_cap=50)
    try:
        candidates = [_cand(i) for i in range(1, 60)]
        job_id = runner.start(candidates, SearchCriteria(commute_constraints=(), budget=Budget()))
        assert job_id is not None
        assert started_second.wait(timeout=2.0)

        runner.cancel(job_id)
        assert runner.poll(job_id) is None
        release_second.set()
        time.sleep(0.05)
        # Should not have continued scanning after #2
        assert len(provider.called_ids) <= 2
    finally:
        release_second.set()
        runner.shutdown(wait=True)
