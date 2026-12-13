"""Integration tests for non-blocking background live scanning at the controller/runtime seam."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from optihome.app.live_scan import LiveScanStatus
from optihome.app.runtime import OptiHomeRuntime
from optihome.app.wizard import WizardState
from optihome.domain import (
    Candidate,
    CommuteConstraint,
    ConstraintUpdate,
    Deal,
    GeocodedLocation,
    GeoPoint,
    HousingType,
    LiveListing,
    LiveListingFetchResult,
    LiveListingsStatus,
    Precision,
    Priority,
    QuestionTopic,
    RelaxationAction,
    RelaxationDecision,
    RelaxationFeedback,
    RelaxationMode,
    RelaxationStatus,
    SearchCriteria,
    SearchOutcome,
    SortCriterion,
    Transaction,
    TransportMode,
    candidate_key,
)
from optihome.ports import (
    Classifier,
    Geocoder,
    HousingRepository,
    IsochroneProvider,
    LiveListingError,
    LiveListingProvider,
    LLMClient,
)

_SQUARE = {
    "type": "Polygon",
    "coordinates": [
        [
            [126.9, 37.4],
            [127.2, 37.4],
            [127.2, 37.6],
            [126.9, 37.6],
            [126.9, 37.4],
        ]
    ],
}


def _tx(location_id: int) -> Transaction:
    return Transaction(
        location_id=location_id,
        housing_type=HousingType.APARTMENT,
        deal=Deal.JEONSE,
        precision=Precision.JIBUN,
        lat=37.5,
        lon=127.0,
        sigungu="서울특별시 강남구",
        jibun=f"역삼동 {location_id}",
        building_name=f"단지{location_id}",
        amount_manwon=30_000,
        monthly_rent_manwon=0,
        floor_space=59.0,
        contract_date="2026-10-15",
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


class _FakeGeocoder(Geocoder):
    def geocode(self, query: str) -> GeocodedLocation:
        return GeocodedLocation(query=query, lat=37.5, lon=127.0, road_address="서울 강남구")


class _FakeIsochrone(IsochroneProvider):
    def get_isochrone(
        self,
        point: GeoPoint,
        max_travel_minutes: int,
        transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT,
    ) -> dict[str, Any]:
        return _SQUARE


class _FakeHousingRepo(HousingRepository):
    def __init__(self, count: int) -> None:
        self._txs = [_tx(i) for i in range(1, count + 1)]

    def query_transactions_in_area(self, area_geojson: Any) -> list[Transaction]:
        return list(self._txs)


class _FakeLLM(LLMClient):
    def parse_constraints(
        self,
        user_text: str,
        current_criteria: SearchCriteria,
        current_topic: QuestionTopic | None,
    ) -> ConstraintUpdate:
        return ConstraintUpdate(
            commute_constraints=(
                CommuteConstraint(
                    label="직장",
                    destination_query="강남역",
                    max_travel_minutes=30,
                    priority=Priority.REQUIRED,
                ),
            )
        )

    def generate_prompt(
        self,
        topic: QuestionTopic | None,
        outcome: SearchOutcome | None,
        criteria: SearchCriteria,
        candidate_count: int | None,
        last_user_text: str | None = None,
        relaxation: Any = None,
    ) -> str:
        return f"prompt:{outcome}:{candidate_count}"

    def parse_relaxation_reply(
        self,
        user_text: str,
        criteria: SearchCriteria,
        relaxation: Any,
    ) -> RelaxationFeedback:
        return RelaxationFeedback()


class _FakeClassifier(Classifier):
    def choose_next_topic(
        self,
        available_topics: list[QuestionTopic],
        criteria: SearchCriteria,
        candidate_count: int,
        last_user_text: str | None = None,
    ) -> QuestionTopic:
        return available_topics[0]

    def choose_relaxation(
        self,
        available_actions: list[RelaxationAction],
        criteria: SearchCriteria,
        candidate_count: int,
        last_user_text: str | None = None,
    ) -> RelaxationDecision:
        return RelaxationDecision(
            action=available_actions[0],
            mode=RelaxationMode.PROPOSE,
        )


class _ScriptedLiveProvider(LiveListingProvider):
    def __init__(self, handler: Callable[[Candidate], LiveListingFetchResult]) -> None:
        self._handler = handler

    def get_cached_listings(self, candidate: Candidate) -> LiveListingFetchResult | None:
        return None

    def fetch_listings(
        self,
        candidate: Candidate,
        *,
        force_refresh: bool = False,
    ) -> LiveListingFetchResult:
        return self._handler(candidate)


def _poll_until_scan_done(
    runtime: OptiHomeRuntime,
    state: WizardState,
    *,
    timeout: float = 3.0,
) -> WizardState:
    deadline = time.monotonic() + timeout
    while state.live_scan_status is LiveScanStatus.RUNNING and time.monotonic() < deadline:
        state = runtime.poll_live_scan(state)
        if state.live_scan_status is LiveScanStatus.RUNNING:
            time.sleep(0.01)
    assert state.live_scan_status is LiveScanStatus.COMPLETED
    return state


def test_submit_reply_starts_non_blocking_live_scan_and_streams_updates(tmp_path: Path) -> None:
    gate = threading.Event()
    second_started = threading.Event()

    def handle(cand: Candidate) -> LiveListingFetchResult:
        if cand.location_id == 1:
            return LiveListingFetchResult(status=LiveListingsStatus.READY, listings=(_listing(1),))
        if cand.location_id == 2:
            second_started.set()
            gate.wait(timeout=2.0)
            return LiveListingFetchResult(status=LiveListingsStatus.UNAVAILABLE, listings=())
        return LiveListingFetchResult(
            status=LiveListingsStatus.READY,
            listings=(_listing(cand.location_id),),
        )

    with OptiHomeRuntime(
        geocoder=_FakeGeocoder(),
        isochrone_provider=_FakeIsochrone(),
        housing_repo=_FakeHousingRepo(15),
        llm=_FakeLLM(),
        classifier=_FakeClassifier(),
        live_listing_provider=_ScriptedLiveProvider(handle),
        cache_path=tmp_path / "cache.sqlite3",
        log_dir=tmp_path / "logs",
    ) as runtime:
        initial = runtime.initial_state()
        state = runtime.submit_reply(initial, "강남역 30분 이내")

        # Must return immediately while scan is running in background
        assert state.live_scan_status is LiveScanStatus.RUNNING
        assert state.live_scan_job_id is not None
        assert state.resolved_outcome is SearchOutcome.TOO_MANY
        assert state.relaxation_status is RelaxationStatus.IDLE

        assert second_started.wait(timeout=2.0)
        mid = runtime.poll_live_scan(state)
        assert mid.live_scan_status is LiveScanStatus.RUNNING
        assert mid.last_result is not None
        assert mid.last_result.live_verification is not None
        assert [c.location_id for c in mid.last_result.live_verification.verified] == [1]

        gate.set()
        done = _poll_until_scan_done(runtime, mid)
        assert done.last_result is not None
        lv = done.last_result.live_verification
        assert lv is not None
        # Target 10 live candidates collected; #2 (NO_LISTINGS) dropped
        assert len(lv.verified) == 10
        assert all(c.location_id != 2 for c in done.last_result.candidates)
        assert done.resolved_outcome is SearchOutcome.TOO_MANY


def test_completed_scan_shortfall_triggers_deferred_too_few_relaxation(tmp_path: Path) -> None:
    def handle(cand: Candidate) -> LiveListingFetchResult:
        if cand.location_id in (1, 2):
            return LiveListingFetchResult(
                status=LiveListingsStatus.READY,
                listings=(_listing(cand.location_id),),
            )
        return LiveListingFetchResult(status=LiveListingsStatus.UNAVAILABLE, listings=())

    with OptiHomeRuntime(
        geocoder=_FakeGeocoder(),
        isochrone_provider=_FakeIsochrone(),
        housing_repo=_FakeHousingRepo(6),
        llm=_FakeLLM(),
        classifier=_FakeClassifier(),
        live_listing_provider=_ScriptedLiveProvider(handle),
        cache_path=tmp_path / "cache.sqlite3",
        log_dir=tmp_path / "logs",
    ) as runtime:
        state = runtime.submit_reply(runtime.initial_state(), "강남역 30분 이내")
        # Mid-scan: 6 candidates remain -> NOT TOO_FEW yet, relaxation NOT started
        assert state.resolved_outcome is SearchOutcome.TARGET_REACHED
        assert state.relaxation_status is RelaxationStatus.IDLE

        done = _poll_until_scan_done(runtime, state)
        assert done.resolved_outcome is SearchOutcome.TOO_FEW
        assert done.relaxation_status is RelaxationStatus.RUNNING
        assert done.relaxation_job_id is not None


def test_on_demand_fetch_folds_back_into_live_verification_result(tmp_path: Path) -> None:
    mode: dict[int, str] = {1: "fail", 2: "live", 3: "live", 4: "live", 5: "live"}

    def handle(cand: Candidate) -> LiveListingFetchResult:
        m = mode.get(cand.location_id, "live")
        if m == "fail":
            raise LiveListingError("temporary timeout")
        if m == "none":
            return LiveListingFetchResult(status=LiveListingsStatus.UNAVAILABLE, listings=())
        return LiveListingFetchResult(
            status=LiveListingsStatus.READY,
            listings=(_listing(cand.location_id),),
        )

    with OptiHomeRuntime(
        geocoder=_FakeGeocoder(),
        isochrone_provider=_FakeIsochrone(),
        housing_repo=_FakeHousingRepo(5),
        llm=_FakeLLM(),
        classifier=_FakeClassifier(),
        live_listing_provider=_ScriptedLiveProvider(handle),
        cache_path=tmp_path / "cache.sqlite3",
        log_dir=tmp_path / "logs",
    ) as runtime:
        state = runtime.submit_reply(runtime.initial_state(), "강남역 30분 이내")
        done = _poll_until_scan_done(runtime, state)
        assert done.last_result is not None
        lv = done.last_result.live_verification
        assert lv is not None
        assert [c.location_id for c in lv.unverified] == [1]
        scanned_before = lv.scanned_count

        # Now #1 succeeds on user click -> promoted to verified, scanned_count unchanged
        mode[1] = "live"
        cand1 = next(c for c in done.last_result.candidates if c.location_id == 1)
        selected = runtime.select_candidate(done, candidate_key(cand1))
        fetched = runtime.fetch_live_listings(selected, force_refresh=True)
        assert fetched.last_result is not None
        lv_after = fetched.last_result.live_verification
        assert lv_after is not None
        assert 1 in [c.location_id for c in lv_after.verified]
        assert lv_after.unverified == ()
        assert lv_after.scanned_count == scanned_before

        # Changing sort restarts background scan cleanly
        resorted = runtime.set_sort_criterion(fetched, SortCriterion.lowest_price())
        assert resorted.live_scan_status is LiveScanStatus.RUNNING
        _poll_until_scan_done(runtime, resorted)


def test_open_session_resumes_unscanned_live_verification_after_reload(tmp_path: Path) -> None:
    """Restoring a session persisted mid-scan (scanned_count=0) auto-resumes background live scan."""
    gate = threading.Event()

    def handle(cand: Candidate) -> LiveListingFetchResult:
        gate.wait(timeout=2.0)
        return LiveListingFetchResult(
            status=LiveListingsStatus.READY,
            listings=(_listing(cand.location_id),),
        )

    session_db = tmp_path / "sessions.sqlite3"
    with OptiHomeRuntime(
        geocoder=_FakeGeocoder(),
        isochrone_provider=_FakeIsochrone(),
        housing_repo=_FakeHousingRepo(5),
        llm=_FakeLLM(),
        classifier=_FakeClassifier(),
        live_listing_provider=_ScriptedLiveProvider(handle),
        cache_path=tmp_path / "cache.sqlite3",
        session_db_path=session_db,
        log_dir=tmp_path / "logs",
    ) as runtime:
        opened = runtime.open_session()
        state = runtime.submit_reply(opened.state, "강남역 30분 이내")
        assert state.live_scan_status is LiveScanStatus.RUNNING
        assert state.last_result is not None
        assert state.last_result.live_verification is not None
        assert state.last_result.live_verification.scanned_count == 0
        runtime.save_session(opened.session_id, state)

        # Simulate a browser refresh / session reload while the original scan had not saved any progress
        gate.set()
        reopened = runtime.open_session(opened.session_id)
        assert reopened.restored is True
        assert reopened.state.live_scan_status is LiveScanStatus.RUNNING
        assert reopened.state.live_scan_job_id is not None

        done = _poll_until_scan_done(runtime, reopened.state)
        assert done.last_result is not None
        lv = done.last_result.live_verification
        assert lv is not None
        assert len(lv.verified) == 5
        assert lv.scanned_count == 5


def test_completed_scan_shortfall_replaces_stale_prompt_with_live_summary(tmp_path: Path) -> None:
    """When live verification flips outcome to TOO_FEW, current_prompt must not claim many results."""
    def handle(_cand: Candidate) -> LiveListingFetchResult:
        return LiveListingFetchResult(status=LiveListingsStatus.UNAVAILABLE, listings=())

    with OptiHomeRuntime(
        geocoder=_FakeGeocoder(),
        isochrone_provider=_FakeIsochrone(),
        housing_repo=_FakeHousingRepo(15),
        llm=_FakeLLM(),
        classifier=_FakeClassifier(),
        live_listing_provider=_ScriptedLiveProvider(handle),
        cache_path=tmp_path / "cache.sqlite3",
        log_dir=tmp_path / "logs",
    ) as runtime:
        state = runtime.submit_reply(runtime.initial_state(), "강남역 30분 이내")
        assert state.resolved_outcome is SearchOutcome.TOO_MANY
        stale_prompt = state.current_prompt

        done = _poll_until_scan_done(runtime, state)
        assert done.resolved_outcome is SearchOutcome.TOO_FEW
        assert done.current_prompt != stale_prompt
        assert "15" in done.current_prompt
        assert "실시간 매물" in done.current_prompt
