"""Tests for the OptiHome Streamlit adaptive guided wizard UI (optihome.app.main)."""

from __future__ import annotations

import ast
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from housing import HousingDB
from shapely.geometry import Point, shape
from streamlit.testing.v1 import AppTest
from traveltime import client as traveltime_client

from optihome.app.live_scan import LiveScanStatus
from optihome.app.runtime import OptiHomeRuntime
from optihome.domain import (
    Candidate,
    CandidateKey,
    CommuteConstraint,
    ConstraintUpdate,
    Deal,
    GeocodedLocation,
    GeoPoint,
    HousingType,
    LiveListing,
    LiveListingFetchResult,
    LiveListingsStatus,
    NeighborhoodAssessment,
    NeighborhoodAssessmentStatus,
    Precision,
    Priority,
    QuestionTopic,
    RelaxationAction,
    RelaxationAttempt,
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
    LiveListingError,
    NeighborhoodAssessmentError,
    TravelTimeError,
    TravelTimeProvider,
)
from optihome.ui import inspection as inspection_ui
from optihome.ui import map as map_ui
from optihome.ui.map import DEFAULT_MAX_MAP_MARKERS, candidate_marker_tooltip

APP_PATH = Path(__file__).resolve().parents[1] / "src" / "optihome" / "app" / "main.py"
INSPECTION_UI_PATH = (
    Path(__file__).resolve().parents[1] / "src" / "optihome" / "ui" / "inspection.py"
)

_ISO: dict[str, object] = {
    "type": "Polygon",
    "coordinates": [
        [[127.0, 37.49], [127.06, 37.49], [127.06, 37.52], [127.0, 37.52], [127.0, 37.49]]
    ],
}


def _rect_poly(min_lon: float, max_lon: float) -> dict[str, Any]:
    return {
        "type": "Polygon",
        "coordinates": [
            [
                [min_lon, 37.49],
                [max_lon, 37.49],
                [max_lon, 37.52],
                [min_lon, 37.52],
                [min_lon, 37.49],
            ]
        ],
    }


class _LocalGeocoder:
    def geocode(self, query: str) -> GeocodedLocation | None:
        return GeocodedLocation(
            query=query,
            lat=37.5000263,
            lon=127.0365456,
            road_address="서울특별시 강남구 테헤란로 152",
        )


class _LocalIsochroneProvider:
    def __init__(self, polygons_by_minutes: Mapping[int, dict[str, Any]] | None = None) -> None:
        self._polygons = dict(polygons_by_minutes or {})

    def get_isochrone(
        self,
        point: GeoPoint,
        max_travel_minutes: int,
        transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT,
    ) -> dict[str, Any]:
        return dict(self._polygons.get(max_travel_minutes, _ISO))


class _LocalHousingRepo:
    def __init__(self, transactions: Sequence[Transaction]) -> None:
        self._transactions = list(transactions)

    def query_transactions_in_area(
        self,
        area_geojson: Mapping[str, Any],
        *,
        housing_types: Sequence[HousingType] | None = None,
        deals: Sequence[Deal] | None = None,
    ) -> list[Transaction]:
        polygon = shape(dict(area_geojson))
        return [
            tx
            for tx in self._transactions
            if polygon.contains(Point(tx.lon, tx.lat))
            and (housing_types is None or tx.housing_type in housing_types)
            and (deals is None or tx.deal in deals)
        ]


def _sample_transactions(
    count: int,
    *,
    precision: Precision = Precision.JIBUN,
) -> list[Transaction]:
    # Space longitudes inside _ISO ([127.0, 127.06]); lon for i=1 is 127.015, i>=2 increases by 0.0001.
    return [
        Transaction(
            housing_type=HousingType.APARTMENT,
            deal=Deal.JEONSE,
            amount_manwon=30_000,
            monthly_rent_manwon=0,
            floor_space=59.5,
            location_id=i,
            precision=precision,
            lat=37.505,
            lon=127.015 + (i - 1) * 0.0001,
            sigungu="서울특별시 강남구 역삼동",
            jibun=f"{i}",
            road=f"테헤란로 {i}",
            building_name=f"테스트아파트 {i}",
            contract_date="2026-10-15",
        )
        for i in range(1, count + 1)
    ]


class _CountingNeighborhoodAssessor:
    def __init__(
        self,
        *,
        results: Sequence[NeighborhoodAssessment | None | Exception] = (),
    ) -> None:
        self.calls: list[int] = []
        self._results = list(results)

    def assess(
        self,
        candidate: Candidate,
        *,
        criteria: SearchCriteria,
    ) -> NeighborhoodAssessment | None:
        self.calls.append(candidate.location_id)
        if self._results:
            outcome = self._results.pop(0) if len(self._results) > 1 else self._results[0]
            if isinstance(outcome, Exception):
                raise outcome
            return outcome
        return NeighborhoodAssessment(
            summary=f"On-demand report for {candidate.address}.",
            highlights=("Close to Line 2 subway",),
            concerns=("Busy main avenue nearby",),
        )


class _CountingLiveListingProvider:
    def __init__(
        self,
        *,
        results: Sequence[LiveListingFetchResult | Exception] = (),
        by_location: Mapping[int, Sequence[LiveListingFetchResult | Exception]] | None = None,
    ) -> None:
        self.calls: list[tuple[int, bool]] = []
        self._results = list(results)
        self._by_location: dict[int, list[LiveListingFetchResult | Exception]] = {
            loc_id: list(items) for loc_id, items in (by_location or {}).items()
        }

    def fetch_listings(
        self,
        candidate: Candidate,
        *,
        force_refresh: bool = False,
    ) -> LiveListingFetchResult:
        self.calls.append((candidate.location_id, force_refresh))
        if candidate.location_id in self._by_location:
            queue = self._by_location[candidate.location_id]
            if queue:
                outcome = queue.pop(0) if len(queue) > 1 else queue[0]
                if isinstance(outcome, Exception):
                    raise outcome
                return outcome
        if self._results:
            outcome = self._results.pop(0) if len(self._results) > 1 else self._results[0]
            if isinstance(outcome, Exception):
                raise outcome
            return outcome
        return LiveListingFetchResult(
            status=LiveListingsStatus.READY,
            listings=(
                LiveListing(
                    article_id=f"art-{candidate.location_id}",
                    housing_type=candidate.housing_type,
                    deal=candidate.deal,
                    amount_manwon=28_000,
                    floor_space_m2=59.5,
                    floor_info="10/18층",
                    listing_url=f"https://new.land.naver.com/articles/art-{candidate.location_id}",
                ),
            ),
            fetched_at="2026-12-12T03:15:00+00:00",
        )


def _make_test_runtime(
    tmp_path: Path,
    *,
    candidate_count: int = 5,
    transactions: Sequence[Transaction] | None = None,
    precision: Precision = Precision.JIBUN,
    updates: Sequence[ConstraintUpdate] = (),
    feedbacks: Sequence[RelaxationFeedback] = (),
    polygons_by_minutes: Mapping[int, dict[str, Any]] | None = None,
    travel_time_provider: TravelTimeProvider | None = None,
    assessor: _CountingNeighborhoodAssessor | None = None,
    live_listing_provider: _CountingLiveListingProvider | None = None,
    cache_name: str = "shell_cache.sqlite",
) -> OptiHomeRuntime:
    return OptiHomeRuntime(
        cache_path=tmp_path / cache_name,
        geocoder=_LocalGeocoder(),
        isochrone_provider=_LocalIsochroneProvider(polygons_by_minutes),
        travel_time_provider=travel_time_provider,
        housing_repo=_LocalHousingRepo(
            list(transactions)
            if transactions is not None
            else _sample_transactions(candidate_count, precision=precision)
        ),
        llm=_StubLLM(updates=updates, feedbacks=feedbacks),
        classifier=_StubClassifier(),
        neighborhood_assessor=assessor or _CountingNeighborhoodAssessor(),
        live_listing_provider=live_listing_provider or _CountingLiveListingProvider(),
    )


class _StubLLM:
    def __init__(
        self,
        updates: Sequence[ConstraintUpdate],
        feedbacks: Sequence[RelaxationFeedback] = (),
    ) -> None:
        self._updates = list(updates)
        self._feedbacks = list(feedbacks)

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
        if not self._feedbacks:
            return RelaxationFeedback()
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
        if relaxation is not None:
            return (
                f"Background easing found +{relaxation.additional_candidates} candidates "
                f"(now {candidate_count}). Accept or revert?"
            )
        if topic is not None:
            return f"Next step prompt for {topic.value}"
        if outcome is SearchOutcome.TOO_FEW:
            return f"Results are sparse ({candidate_count}). What can you compromise on?"
        return f"Results ready ({candidate_count} candidates)"


class _StubClassifier:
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
        return RelaxationDecision(
            action=available_actions[0],
            mode=RelaxationMode.AUTO_APPLY,
        )


def test_workspace_exposes_data_layer_clients() -> None:
    assert HousingDB is not None
    assert callable(traveltime_client)


def test_streamlit_shell_boots_with_guided_wizard_card_and_no_chat_log() -> None:
    at = AppTest.from_file(str(APP_PATH))
    at.run(timeout=15)

    assert not at.exception
    assert len(at.title) == 1
    assert "OptiHome" in at.title[0].value
    assert len(at.text_area) == 1
    assert len(at.chat_message) == 0


def test_guided_wizard_updates_constraints_map_and_ranked_results_live(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("optihome.ui.map.st_folium", lambda *_args, **_kwargs: {})
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    with _make_test_runtime(
        tmp_path,
        candidate_count=15,
        updates=[
            ConstraintUpdate(
                commute_constraints=(work,),
                budget_max_deposit=50_000,
                deals=(Deal.JEONSE,),
                housing_types=(HousingType.APARTMENT,),
                min_floor_space=59.0,
            ),
            ConstraintUpdate(),  # Exhaust EXTRA_COMMUTE -> TARGET_REACHED
        ],
    ) as runtime:
        at = AppTest.from_file(str(APP_PATH))
        at.session_state["runtime"] = runtime
        at.run(timeout=15)
        assert not at.exception

        # Turn 1: multi-constraint open-ended reply
        at.text_area[0].input("Work at 테헤란로 152 within 30m, jeonse apartment under 5억, 59m²")
        at.button[0].click().run(timeout=15)

        assert not at.exception
        assert any(
            "optihome-result-summary" in h.value and "후보 단지" in h.value and "15곳" in h.value
            for h in at.html
        )
        assert any("Next step prompt for extra_commute" in md.value for md in at.markdown)
        assert at.number_input(key="manual_criteria_max_deposit").value == 50_000

        # Turn 2: exhaust last topic -> resolveOutcome transitions TOO_MANY -> TARGET_REACHED
        at.text_area[0].input("No other destinations")
        at.button[0].click().run(timeout=15)

        assert not at.exception
        state = at.session_state["wizard_state"]
        assert state.resolved_outcome is SearchOutcome.TARGET_REACHED
        assert len(state.last_result.candidates) == 15
        assert any("테스트아파트 1" in md.value for md in at.markdown)
        assert any("지도에 전체 15곳 표시" in c.value for c in at.caption)


def test_streamlit_sparse_results_runs_background_relaxation_and_reports_update(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("optihome.ui.map.st_folium", lambda *_args, **_kwargs: {})
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=10,
        priority=Priority.REQUIRED,
    )
    # 10m polygon includes only tx 1 (lon=127.015); 25m polygon includes all 6 (127.015..127.0155)
    with _make_test_runtime(
        tmp_path,
        candidate_count=6,
        updates=[ConstraintUpdate(commute_constraints=(work,), budget_max_deposit=30_000)],
        feedbacks=[RelaxationFeedback(accept_relaxed=True)],
        polygons_by_minutes={
            10: _rect_poly(127.0149, 127.01505),
            25: _rect_poly(127.0149, 127.016),
        },
    ) as runtime:
        at = AppTest.from_file(str(APP_PATH))
        at.session_state["runtime"] = runtime
        at.run(timeout=15)

        at.text_area[0].input("Work at 테헤란로 152 within 10m, deposit 3억")
        at.button[0].click().run(timeout=15)
        assert not at.exception

        # Give background thread a brief moment to complete, then rerun so poll_relaxation folds it in
        deadline = time.monotonic() + 3.0
        while (
            at.session_state["wizard_state"].relaxation_status is RelaxationStatus.RUNNING
            and time.monotonic() < deadline
        ):
            time.sleep(0.02)
            at.run(timeout=15)

        assert not at.exception
        state = at.session_state["wizard_state"]
        assert state.relaxation_status is RelaxationStatus.READY
        assert state.pending_relaxation is not None
        assert any(
            "optihome-result-summary" in h.value and "후보 단지" in h.value and "6곳" in h.value
            for h in at.html
        )
        assert any("+5" in md.value for md in at.markdown)

        # User accepts eased constraints -> transitions to TARGET_REACHED
        at.text_area[0].input("Accept the eased commute time")
        at.button[0].click().run(timeout=15)
        assert not at.exception
        final_state = at.session_state["wizard_state"]
        assert final_state.resolved_outcome is SearchOutcome.TARGET_REACHED
        assert final_state.pending_relaxation is None


def test_clicking_candidate_pin_displays_user_driven_inspection_card_and_precision_caveat(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    click_payload: dict[str, Any] = {}
    monkeypatch.setattr(
        "optihome.ui.map.st_folium",
        lambda *_args, **_kwargs: dict(click_payload),
    )

    with _make_test_runtime(
        tmp_path,
        candidate_count=15,
        precision=Precision.DONG,
        updates=[
            ConstraintUpdate(
                commute_constraints=(work,),
                budget_max_deposit=40_000,
            )
        ],
    ) as runtime:
        at = AppTest.from_file(str(APP_PATH))
        at.session_state["runtime"] = runtime
        at.run(timeout=15)

        at.text_area[0].input("Work at 테헤란로 152 within 30m, deposit under 4억")
        at.button[0].click().run(timeout=15)
        assert not at.exception

        # Pick an unchecked candidate pin (index 3) so live listings stay IDLE while checking attributes
        selected = at.session_state["wizard_state"].last_result.candidates[3]
        click_payload["last_object_clicked_tooltip"] = candidate_marker_tooltip(selected)
        click_payload["last_object_clicked"] = {"lat": selected.lat, "lng": selected.lon}
        click_payload["last_object_clicked_count"] = 1
        at.run(timeout=15)

        assert not at.exception
        assert any(selected.building_name in sh.value for sh in at.subheader)
        assert any("3억" in md.value for md in at.markdown)
        assert any("동 단위" in info.value for info in at.info)
        # Unrequested attributes (floor space, transaction count) must not appear in the inspection card
        inspection = runtime.inspect_candidate(at.session_state["wizard_state"])
        assert inspection is not None
        assert all("면적" not in attr.label for attr in inspection.attributes)
        assert not any("실거래" in md.value for md in at.markdown)

        # Closing the card clears selection and does not immediately reopen on the same click payload
        close_btn = next(b for b in at.button if b.label == "닫기")
        close_btn.click().run(timeout=15)
        assert not at.exception
        assert not any(selected.building_name in sh.value for sh in at.subheader)

        # Re-clicking the same pin increments last_object_clicked_count and re-opens the card
        click_payload["last_object_clicked_count"] = 2
        at.run(timeout=15)
        assert not at.exception
        assert any(selected.building_name in sh.value for sh in at.subheader)


def test_inspection_card_requests_neighborhood_assessment_through_runtime_and_uses_single_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assessor = _CountingNeighborhoodAssessor()
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    click_payload: dict[str, Any] = {}
    monkeypatch.setattr(
        "optihome.ui.map.st_folium",
        lambda *_args, **_kwargs: dict(click_payload),
    )

    with _make_test_runtime(
        tmp_path,
        candidate_count=4,
        updates=[ConstraintUpdate(commute_constraints=(work,))],
        assessor=assessor,
    ) as runtime:
        at = AppTest.from_file(str(APP_PATH))
        at.session_state["runtime"] = runtime
        at.run(timeout=15)

        at.text_area[0].input("Work at 테헤란로 152 within 30m")
        at.button[0].click().run(timeout=15)

        selected = at.session_state["wizard_state"].last_result.candidates[0]
        click_payload["last_object_clicked_tooltip"] = candidate_marker_tooltip(selected)
        click_payload["last_object_clicked"] = {"lat": selected.lat, "lng": selected.lon}
        click_payload["last_object_clicked_count"] = 1
        at.run(timeout=15)

        # Pin selection is instant: assessor has not been called yet, button is shown
        assert not at.exception
        assert assessor.calls == []
        gen_btn = next(b for b in at.button if b.label == "주변 환경 분석 생성")

        # Clicking the button executes through runtime orchestration and displays the assessment
        gen_btn.click().run(timeout=15)
        assert not at.exception
        assert assessor.calls == [selected.location_id]
        assert (
            at.session_state["wizard_state"].neighborhood_assessment.status
            is NeighborhoodAssessmentStatus.READY
        )
        assert any("On-demand report for" in md.value for md in at.markdown)
        assert any("Close to Line 2 subway" in md.value for md in at.markdown)
        assert any("Busy main avenue nearby" in md.value for md in at.markdown)

        # Subsequent passive reruns display from WizardState without calling assessor again
        at.run(timeout=15)
        assert not at.exception
        assert assessor.calls == [selected.location_id]
        assert any("On-demand report for" in md.value for md in at.markdown)

        # Closing, re-opening the same pin, and requesting again hits the single SqliteApiCache
        next(b for b in at.button if b.label == "닫기").click().run(timeout=15)
        assert not at.exception
        click_payload["last_object_clicked_count"] = 2
        at.run(timeout=15)
        assert not at.exception
        reopened_btn = next(b for b in at.button if b.label == "주변 환경 분석 생성")
        reopened_btn.click().run(timeout=15)
        assert not at.exception
        assert assessor.calls == [selected.location_id]
        assert any("On-demand report for" in md.value for md in at.markdown)


def test_neighborhood_assessment_degrades_gracefully_on_error_and_allows_retry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recovered = NeighborhoodAssessment(
        summary="Recovered neighborhood summary.",
        highlights=("Easy walk to subway",),
        concerns=("Traffic during rush hour",),
    )
    failing_assessor = _CountingNeighborhoodAssessor(
        results=[
            NeighborhoodAssessmentError("Gemini temporarily unavailable"),
            recovered,
        ]
    )
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    click_payload: dict[str, Any] = {}
    monkeypatch.setattr(
        "optihome.ui.map.st_folium",
        lambda *_args, **_kwargs: dict(click_payload),
    )

    with _make_test_runtime(
        tmp_path,
        candidate_count=4,
        updates=[ConstraintUpdate(commute_constraints=(work,))],
        assessor=failing_assessor,
    ) as runtime:
        at = AppTest.from_file(str(APP_PATH))
        at.session_state["runtime"] = runtime
        at.run(timeout=15)

        at.text_area[0].input("Work at 테헤란로 152 within 30m")
        at.button[0].click().run(timeout=15)

        selected = at.session_state["wizard_state"].last_result.candidates[0]
        click_payload["last_object_clicked_tooltip"] = candidate_marker_tooltip(selected)
        click_payload["last_object_clicked"] = {"lat": selected.lat, "lng": selected.lon}
        at.run(timeout=15)

        gen_btn = next(b for b in at.button if b.label == "주변 환경 분석 생성")
        gen_btn.click().run(timeout=15)

        assert not at.exception
        assert len(failing_assessor.calls) == 1
        assert (
            at.session_state["wizard_state"].neighborhood_assessment.status
            is NeighborhoodAssessmentStatus.FAILED
        )
        assert any("Gemini temporarily unavailable" in w.value for w in at.warning)

        # Passive rerun preserves the warning without re-invoking the failing assessor
        at.run(timeout=15)
        assert not at.exception
        assert len(failing_assessor.calls) == 1
        assert any("Gemini temporarily unavailable" in w.value for w in at.warning)

        # Retrying after transient outage succeeds and clears the warning
        retry_btn = next(b for b in at.button if b.label == "주변 환경 분석 생성")
        retry_btn.click().run(timeout=15)
        assert not at.exception
        assert len(failing_assessor.calls) == 2
        assert not at.warning
        assert any("Recovered neighborhood summary." in md.value for md in at.markdown)


def test_neighborhood_assessment_displays_info_when_assessor_returns_none(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assessor = _CountingNeighborhoodAssessor(results=[None])
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    click_payload: dict[str, Any] = {}
    monkeypatch.setattr(
        "optihome.ui.map.st_folium",
        lambda *_args, **_kwargs: dict(click_payload),
    )

    with _make_test_runtime(
        tmp_path,
        candidate_count=4,
        updates=[ConstraintUpdate(commute_constraints=(work,))],
        assessor=assessor,
    ) as runtime:
        at = AppTest.from_file(str(APP_PATH))
        at.session_state["runtime"] = runtime
        at.run(timeout=15)

        at.text_area[0].input("Work at 테헤란로 152 within 30m")
        at.button[0].click().run(timeout=15)

        selected = at.session_state["wizard_state"].last_result.candidates[0]
        click_payload["last_object_clicked_tooltip"] = candidate_marker_tooltip(selected)
        click_payload["last_object_clicked"] = {"lat": selected.lat, "lng": selected.lon}
        at.run(timeout=15)

        next(b for b in at.button if b.label == "주변 환경 분석 생성").click().run(
            timeout=15
        )
        assert not at.exception
        assert (
            at.session_state["wizard_state"].neighborhood_assessment.status
            is NeighborhoodAssessmentStatus.UNAVAILABLE
        )
        assert any("주변 환경 분석 정보가 아직 없어요" in info.value for info in at.info)


def test_capped_map_notice_renders_only_when_candidates_exceed_map_cap(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    monkeypatch.setattr("optihome.ui.map.st_folium", lambda *_args, **_kwargs: {})

    # Case 1: within map cap (15 <= DEFAULT_MAX_MAP_MARKERS) -> no capped-map notice
    with _make_test_runtime(
        tmp_path,
        candidate_count=15,
        updates=[ConstraintUpdate(commute_constraints=(work,))],
        cache_name="small_cache.sqlite",
    ) as small_runtime:
        at_small = AppTest.from_file(str(APP_PATH))
        at_small.session_state["runtime"] = small_runtime
        at_small.run(timeout=15)
        at_small.text_area[0].input("Work at 테헤란로 152 within 30m")
        at_small.button[0].click().run(timeout=15)

        assert not at_small.exception
        assert not any("지도에 표시돼요" in c.value for c in at_small.caption)

    # Case 2: exceeds map cap -> capped-map notice renders and ranked caption is honest
    total = DEFAULT_MAX_MAP_MARKERS + 50
    with _make_test_runtime(
        tmp_path,
        candidate_count=total,
        updates=[
            ConstraintUpdate(
                commute_constraints=(work,),
                budget_max_deposit=50_000,
                deals=(Deal.JEONSE,),
                housing_types=(HousingType.APARTMENT,),
                min_floor_space=59.0,
            ),
            ConstraintUpdate(),  # Exhaust EXTRA_COMMUTE -> TARGET_REACHED with > cap candidates
        ],
        cache_name="large_cache.sqlite",
    ) as large_runtime:
        at_large = AppTest.from_file(str(APP_PATH))
        at_large.session_state["runtime"] = large_runtime
        at_large.run(timeout=15)

        at_large.text_area[0].input(
            "Work at 테헤란로 152 within 30m, jeonse apartment under 5억, 59m²"
        )
        at_large.button[0].click().run(timeout=15)

        assert not at_large.exception
        assert any(
            "optihome-result-summary" in h.value
            and "후보 단지" in h.value
            and f"{total:,}곳" in h.value
            for h in at_large.html
        )
        expected_notice = (
            f"전체 {total:,}곳 중 상위 {DEFAULT_MAX_MAP_MARKERS:,}곳만 지도에 표시돼요"
        )
        assert any(expected_notice in c.value for c in at_large.caption)

        # Turn 2: exhaust last topic -> TARGET_REACHED with > cap candidates
        at_large.text_area[0].input("No other destinations")
        at_large.button[0].click().run(timeout=15)

        assert not at_large.exception
        assert any(
            f"지도에는 상위 {DEFAULT_MAX_MAP_MARKERS:,}곳 표시" in c.value for c in at_large.caption
        )
        assert not any(f"지도에 전체 {total:,}곳 표시" in c.value for c in at_large.caption)


def test_ranked_candidate_inspect_button_opens_card_syncs_map_and_close_restores_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assessor = _CountingNeighborhoodAssessor()
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    seen_selected_keys: list[CandidateKey | None] = []
    real_render_map = map_ui.render_map

    def _spy_render_map(*args: Any, **kwargs: Any) -> dict[str, Any]:
        seen_selected_keys.append(kwargs.get("selected_candidate_key"))
        return real_render_map(*args, **kwargs)

    monkeypatch.setattr("optihome.ui.map.st_folium", lambda *_args, **_kwargs: {})
    monkeypatch.setattr("optihome.ui.map.render_map", _spy_render_map)

    with _make_test_runtime(
        tmp_path,
        candidate_count=5,
        updates=[
            ConstraintUpdate(
                commute_constraints=(work,),
                budget_max_deposit=50_000,
                deals=(Deal.JEONSE,),
                housing_types=(HousingType.APARTMENT,),
                min_floor_space=59.0,
            ),
        ],
        assessor=assessor,
    ) as runtime:
        at = AppTest.from_file(str(APP_PATH))
        at.session_state["runtime"] = runtime
        at.run(timeout=15)

        at.text_area[0].input("Work at 테헤란로 152 within 30m, jeonse apartment under 5억, 59m²")
        at.button[0].click().run(timeout=15)
        assert not at.exception

        state = at.session_state["wizard_state"]
        assert state.resolved_outcome is SearchOutcome.TARGET_REACHED
        target = state.last_result.candidates[1]
        target_key = candidate_key(target)
        btn_key = (
            f"inspect_ranked_{target.location_id}_{target.housing_type.value}_{target.deal.value}"
        )

        inspect_btn = next(b for b in at.button if b.key == btn_key)
        assert inspect_btn.label == "상세 보기"
        assert not inspect_btn.disabled

        seen_selected_keys.clear()
        inspect_btn.click().run(timeout=15)
        assert not at.exception

        # Selected key is stored on WizardState, passed to render_map, inspection card renders on-demand
        assert at.session_state["wizard_state"].selected_candidate_key == target_key
        assert seen_selected_keys[-1] == target_key
        assert any(target.building_name in sh.value for sh in at.subheader)
        assert assessor.calls == []

        # Requesting neighborhood assessment flows through runtime and displays the assessment
        next(b for b in at.button if b.label == "주변 환경 분석 생성").click().run(
            timeout=15
        )
        assert not at.exception
        assert assessor.calls == [target.location_id]
        assert any(f"On-demand report for {target.address}." in md.value for md in at.markdown)

        # Ranked list reflects the selected state with a disabled "Inspecting" button
        selected_btn = next(b for b in at.button if b.key == btn_key)
        assert selected_btn.label == "상세 보는 중"
        assert selected_btn.disabled

        # Closing the inspection card clears selection, updates render_map, and restores "Inspect"
        seen_selected_keys.clear()
        close_btn = next(b for b in at.button if b.label == "닫기")
        close_btn.click().run(timeout=15)
        assert not at.exception

        assert at.session_state["wizard_state"].selected_candidate_key is None
        assert seen_selected_keys[-1] is None
        assert not any(target.building_name in sh.value for sh in at.subheader)
        restored_btn = next(b for b in at.button if b.key == btn_key)
        assert restored_btn.label == "상세 보기"
        assert not restored_btn.disabled


def test_map_pin_click_immediately_syncs_render_map_highlight_without_looping(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    click_payload: dict[str, Any] = {}
    seen_selected_keys: list[CandidateKey | None] = []
    real_render_map = map_ui.render_map

    def _spy_render_map(*args: Any, **kwargs: Any) -> dict[str, Any]:
        seen_selected_keys.append(kwargs.get("selected_candidate_key"))
        return real_render_map(*args, **kwargs)

    monkeypatch.setattr(
        "optihome.ui.map.st_folium",
        lambda *_args, **_kwargs: dict(click_payload),
    )
    monkeypatch.setattr("optihome.ui.map.render_map", _spy_render_map)

    with _make_test_runtime(
        tmp_path,
        candidate_count=5,
        updates=[
            ConstraintUpdate(
                commute_constraints=(work,),
                budget_max_deposit=50_000,
                deals=(Deal.JEONSE,),
                housing_types=(HousingType.APARTMENT,),
                min_floor_space=59.0,
            ),
        ],
    ) as runtime:
        at = AppTest.from_file(str(APP_PATH))
        at.session_state["runtime"] = runtime
        at.run(timeout=15)

        at.text_area[0].input("Work at 테헤란로 152 within 30m, jeonse apartment under 5억, 59m²")
        at.button[0].click().run(timeout=15)
        assert not at.exception

        selected = at.session_state["wizard_state"].last_result.candidates[0]
        selected_key = candidate_key(selected)
        btn_key = (
            f"inspect_ranked_{selected.location_id}_"
            f"{selected.housing_type.value}_{selected.deal.value}"
        )

        seen_selected_keys.clear()
        click_payload["last_object_clicked_tooltip"] = candidate_marker_tooltip(selected)
        click_payload["last_object_clicked"] = {"lat": selected.lat, "lng": selected.lon}
        click_payload["last_object_clicked_count"] = 1
        at.run(timeout=15)

        assert not at.exception
        assert at.session_state["wizard_state"].selected_candidate_key == selected_key
        # First render saw None, guarded rerun immediately passed selected_key, and stopped (no loop)
        assert seen_selected_keys == [None, selected_key]
        assert any(selected.building_name in sh.value for sh in at.subheader)
        ranked_btn = next(b for b in at.button if b.key == btn_key)
        assert ranked_btn.label == "상세 보는 중"
        assert ranked_btn.disabled

        # A subsequent rerun with the same click payload does not re-trigger another rerun
        seen_selected_keys.clear()
        at.run(timeout=15)
        assert not at.exception
        assert seen_selected_keys == [selected_key]


def test_inspection_ui_is_pure_presentation_without_ports_cache_or_panel_factories() -> None:
    tree = ast.parse(INSPECTION_UI_PATH.read_text(encoding="utf-8"))
    imported_modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported_modules.append(node.module)

    forbidden_prefixes = ("optihome.ports", "optihome.adapters", "optihome.app")
    assert not any(
        mod == prefix or mod.startswith(f"{prefix}.")
        for mod in imported_modules
        for prefix in forbidden_prefixes
    )
    assert not hasattr(inspection_ui, "NeighborhoodPanelRenderer")
    assert not hasattr(inspection_ui, "make_neighborhood_panel")
    assert not hasattr(inspection_ui, "make_on_demand_neighborhood_panel")
    assert not hasattr(inspection_ui, "_ASSESSMENT_SESSION_KEY")


def test_streamlit_entrypoint_does_not_import_concrete_adapters_or_bypass_runtime() -> None:
    source = APP_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported_modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported_modules.append(node.module)

    assert not any(
        mod == "optihome.adapters" or mod.startswith("optihome.adapters.")
        for mod in imported_modules
    )
    assert "optihome.app.runtime" in imported_modules
    assert "neighborhood_panel" not in source
    assert "neighborhood_assessor" not in source
    assert "live_listing_provider" not in source
    assert "wizard_controller" not in source


def test_streamlit_shell_delegates_to_runtime_and_rotates_run_id_on_start_over(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("optihome.ui.map.st_folium", lambda *_args, **_kwargs: {})

    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    with _make_test_runtime(
        tmp_path,
        candidate_count=5,
        updates=[
            ConstraintUpdate(
                commute_constraints=(work,),
                budget_max_deposit=50_000,
                deals=(Deal.JEONSE,),
                housing_types=(HousingType.APARTMENT,),
                min_floor_space=59.0,
            )
        ],
        cache_name="streamlit_runtime.sqlite",
    ) as runtime:
        at = AppTest.from_file(str(APP_PATH))
        at.session_state["runtime"] = runtime
        at.run(timeout=15)

        assert not at.exception
        initial_state = at.session_state["wizard_state"]
        initial_run_id = initial_state.run_id
        assert initial_run_id

        at.text_area[0].input("Work at 테헤란로 152 within 30m, jeonse apartment under 5억, 59m²")
        at.button[0].click().run(timeout=15)

        assert not at.exception
        after_turn = at.session_state["wizard_state"]
        assert after_turn.run_id == initial_run_id
        assert after_turn.resolved_outcome is SearchOutcome.TARGET_REACHED
        assert any(
            "optihome-result-summary" in h.value and "후보 단지" in h.value and "5곳" in h.value
            for h in at.html
        )

        start_over_btn = next(b for b in at.button if b.label == "처음부터 다시")
        start_over_btn.click().run(timeout=15)

        assert not at.exception
        reset_state = at.session_state["wizard_state"]
        assert reset_state.step_number == 1
        assert reset_state.last_result is None
        assert reset_state.run_id
        assert reset_state.run_id != initial_run_id


def test_inspection_card_fetches_caches_and_refreshes_live_listings_per_candidate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    initial_result = LiveListingFetchResult(
        status=LiveListingsStatus.READY,
        listings=(
            LiveListing(
                article_id="art-match-1",
                housing_type=HousingType.APARTMENT,
                deal=Deal.JEONSE,
                amount_manwon=29_000,
                floor_space_m2=59.5,
                floor_info="8/15층",
                listing_url="https://new.land.naver.com/articles/art-match-1",
            ),
            LiveListing(
                article_id="art-over-budget",
                housing_type=HousingType.APARTMENT,
                deal=Deal.JEONSE,
                amount_manwon=60_000,
                floor_space_m2=84.0,
                floor_info="14/15층",
                listing_url="https://new.land.naver.com/articles/art-over-budget",
            ),
        ),
        fetched_at="2026-12-12T03:20:00+00:00",
    )
    refreshed_result = LiveListingFetchResult(
        status=LiveListingsStatus.READY,
        listings=(
            LiveListing(
                article_id="art-fresh-2",
                housing_type=HousingType.APARTMENT,
                deal=Deal.JEONSE,
                amount_manwon=27_500,
                floor_space_m2=60.1,
                floor_info="11/15층",
                listing_url="https://new.land.naver.com/articles/art-fresh-2",
            ),
        ),
        fetched_at="2026-12-12T03:25:00+00:00",
    )
    provider = _CountingLiveListingProvider(
        by_location={
            1: [initial_result, refreshed_result],
            2: [initial_result],
            3: [initial_result],
            11: [initial_result, refreshed_result],
        }
    )
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    click_payload: dict[str, Any] = {}
    monkeypatch.setattr(
        "optihome.ui.map.st_folium",
        lambda *_args, **_kwargs: dict(click_payload),
    )

    with _make_test_runtime(
        tmp_path,
        candidate_count=12,
        updates=[ConstraintUpdate(commute_constraints=(work,), budget_max_deposit=40_000)],
        live_listing_provider=provider,
    ) as runtime:
        at = AppTest.from_file(str(APP_PATH))
        at.session_state["runtime"] = runtime
        at.run(timeout=15)

        at.text_area[0].input("Work at 테헤란로 152 within 30m, deposit under 4억")
        at.button[0].click().run(timeout=15)
        deadline = time.monotonic() + 3.0
        while (
            at.session_state["wizard_state"].live_scan_status is LiveScanStatus.RUNNING
            and time.monotonic() < deadline
        ):
            time.sleep(0.02)
            at.run(timeout=15)

        # First 10 candidates were live-verified during background scan; candidates 11..12 remain unchecked
        expected_initial_calls = [(i, False) for i in range(1, 11)]
        assert provider.calls == expected_initial_calls

        # Clicking verified candidate 1 shows pre-loaded live listings immediately with 0 extra scrapes
        verified_cand = at.session_state["wizard_state"].last_result.candidates[0]
        click_payload["last_object_clicked_tooltip"] = candidate_marker_tooltip(verified_cand)
        click_payload["last_object_clicked"] = {"lat": verified_cand.lat, "lng": verified_cand.lon}
        click_payload["last_object_clicked_count"] = 1
        at.run(timeout=15)
        assert not at.exception
        assert provider.calls == expected_initial_calls
        assert at.session_state["wizard_state"].live_listings.status is LiveListingsStatus.READY
        verified_md = "\n".join(md.value for md in at.markdown)
        assert "2억 9,000만원" in verified_md
        assert "8/15층" in verified_md
        assert "6억" not in verified_md

        # Clicking unchecked candidate 11 pin automatically triggers live lookup and promotes it to verified
        selected = at.session_state["wizard_state"].last_result.candidates[10]
        click_payload["last_object_clicked_tooltip"] = candidate_marker_tooltip(selected)
        click_payload["last_object_clicked"] = {"lat": selected.lat, "lng": selected.lon}
        click_payload["last_object_clicked_count"] = 2
        at.run(timeout=15)

        assert not at.exception
        assert provider.calls == [*expected_initial_calls, (selected.location_id, False)]
        live_state = at.session_state["wizard_state"].live_listings
        assert live_state.status is LiveListingsStatus.READY
        assert live_state.fetched_at
        markdown_text = "\n".join(md.value for md in at.markdown)
        assert "2억 9,000만원" in markdown_text
        assert "8/15층" in markdown_text
        assert "https://new.land.naver.com/articles/art-match-1" in markdown_text
        assert "6억" not in markdown_text
        assert any(live_state.fetched_at in c.value for c in at.caption)

        # Closing and reopening the same pin immediately renders cached listings without re-scraping
        next(b for b in at.button if b.label == "닫기").click().run(timeout=15)
        assert not at.exception
        click_payload["last_object_clicked_count"] = 3
        at.run(timeout=15)
        assert not at.exception
        assert provider.calls == [*expected_initial_calls, (selected.location_id, False)]
        assert at.session_state["wizard_state"].live_listings.status is LiveListingsStatus.READY
        assert any("2억 9,000만원" in md.value for md in at.markdown)

        # Clicking Refresh listings busts only this candidate's cache (force_refresh=True)
        refresh_btn = next(b for b in at.button if b.label == "매물 새로고침")
        refresh_btn.click().run(timeout=15)
        assert not at.exception
        assert provider.calls == [
            *expected_initial_calls,
            (selected.location_id, False),
            (selected.location_id, True),
        ]
        refreshed_state = at.session_state["wizard_state"].live_listings
        assert refreshed_state.fetched_at
        refreshed_md = "\n".join(md.value for md in at.markdown)
        assert "2억 7,500만원" in refreshed_md
        assert "11/15층" in refreshed_md
        assert "https://new.land.naver.com/articles/art-fresh-2" in refreshed_md
        assert any(refreshed_state.fetched_at in c.value for c in at.caption)


def test_inspection_card_live_listings_handles_failed_unavailable_and_zero_matches(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = _CountingLiveListingProvider(
        by_location={
            11: [
                LiveListingError("Naver Land scrape timed out"),
                LiveListingFetchResult(
                    status=LiveListingsStatus.UNAVAILABLE,
                    fetched_at="2026-12-12T03:30:00+00:00",
                ),
            ]
        }
    )
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    click_payload: dict[str, Any] = {}
    monkeypatch.setattr(
        "optihome.ui.map.st_folium",
        lambda *_args, **_kwargs: dict(click_payload),
    )

    with _make_test_runtime(
        tmp_path,
        candidate_count=12,
        updates=[ConstraintUpdate(commute_constraints=(work,), budget_max_deposit=40_000)],
        live_listing_provider=provider,
    ) as runtime:
        at = AppTest.from_file(str(APP_PATH))
        at.session_state["runtime"] = runtime
        at.run(timeout=15)

        at.text_area[0].input("Work at 테헤란로 152 within 30m, deposit under 4억")
        at.button[0].click().run(timeout=15)
        deadline = time.monotonic() + 3.0
        while (
            at.session_state["wizard_state"].live_scan_status is LiveScanStatus.RUNNING
            and time.monotonic() < deadline
        ):
            time.sleep(0.02)
            at.run(timeout=15)

        # Candidate 11 is unchecked -> clicking its pin auto-triggers lookup and surfaces FAILED + retry
        selected = at.session_state["wizard_state"].last_result.candidates[10]
        click_payload["last_object_clicked_tooltip"] = candidate_marker_tooltip(selected)
        click_payload["last_object_clicked"] = {"lat": selected.lat, "lng": selected.lon}
        click_payload["last_object_clicked_count"] = 1
        at.run(timeout=15)

        # 1. FAILED: warning with error detail and retry button
        assert not at.exception
        assert at.session_state["wizard_state"].live_listings.status is LiveListingsStatus.FAILED
        assert any("Naver Land scrape timed out" in w.value for w in at.warning)

        # 2. Retry -> UNAVAILABLE: candidate dropped from remaining pool via apply_on_demand_live_check
        next(b for b in at.button if b.label == "실시간 매물 다시 시도").click().run(timeout=15)
        assert not at.exception
        state_after_unavail = at.session_state["wizard_state"]
        assert all(
            c.location_id != selected.location_id
            for c in state_after_unavail.last_result.candidates
        )
        assert provider.calls == [
            *[(i, False) for i in range(1, 11)],
            (selected.location_id, False),
            (selected.location_id, True),
        ]


def test_streamlit_shell_passes_required_preferred_overlap_to_map_without_filtering(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    req_work = CommuteConstraint(
        label="직장",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    pref_gym = CommuteConstraint(
        label="헬스장",
        destination_query="강남역",
        max_travel_minutes=15,
        priority=Priority.PREFERRED,
    )
    seen_overlaps: list[Mapping[str, Any] | None] = []
    real_render_map = map_ui.render_map

    def _spy_render_map(*args: Any, **kwargs: Any) -> dict[str, Any]:
        seen_overlaps.append(kwargs.get("preferred_overlap_geojson"))
        return real_render_map(*args, **kwargs)

    monkeypatch.setattr("optihome.ui.map.st_folium", lambda *_args, **_kwargs: {})
    monkeypatch.setattr("optihome.ui.map.render_map", _spy_render_map)

    # 30m required polygon covers all 5 candidates (lon 127.015..127.0154);
    # 15m preferred polygon covers only a subset (lon 127.01525..127.04).
    with _make_test_runtime(
        tmp_path,
        candidate_count=5,
        updates=[ConstraintUpdate(commute_constraints=(req_work, pref_gym))],
        polygons_by_minutes={
            30: _rect_poly(127.00, 127.06),
            15: _rect_poly(127.01525, 127.04),
        },
        cache_name="overlap_shell_cache.sqlite",
    ) as runtime:
        at = AppTest.from_file(str(APP_PATH))
        at.session_state["runtime"] = runtime
        at.run(timeout=15)

        at.text_area[0].input("테헤란로 152 필수 30분, 강남역 헬스장 선호 15분")
        at.button[0].click().run(timeout=15)

        assert not at.exception
        state = at.session_state["wizard_state"]
        assert state.last_result is not None
        # Preferred never filters out candidates
        assert len(state.last_result.candidates) == 5
        assert seen_overlaps[-1] is not None
        assert shape(dict(seen_overlaps[-1])).bounds == pytest.approx(
            (127.01525, 37.49, 127.04, 37.52)
        )


class _LocalTravelTimeProvider:
    def __init__(
        self,
        durations: Mapping[int, int | None] | None = None,
        *,
        error: Exception | None = None,
    ) -> None:
        self._durations = dict(durations or {})
        self._error = error

    def get_travel_minutes(
        self,
        *,
        origins: Mapping[int, GeoPoint],
        destination: GeoPoint,
        max_travel_minutes: int,
        transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT,
    ) -> dict[int, int | None]:
        if self._error is not None:
            raise self._error
        return {loc_id: self._durations.get(loc_id) for loc_id in origins}


def _diverse_sort_transactions() -> list[Transaction]:
    # 4 candidates inside _ISO with distinct prices, floor spaces, and coordinates
    return [
        Transaction(
            housing_type=HousingType.APARTMENT,
            deal=Deal.JEONSE,
            amount_manwon=50_000,
            monthly_rent_manwon=0,
            floor_space=84.5,
            location_id=1,
            precision=Precision.JIBUN,
            lat=37.501,
            lon=127.015,
            sigungu="서울특별시 강남구 역삼동",
            jibun="1",
            road="테헤란로 1",
            building_name="넓은아파트",
            contract_date="2026-10-15",
        ),
        Transaction(
            housing_type=HousingType.APARTMENT,
            deal=Deal.JEONSE,
            amount_manwon=25_000,
            monthly_rent_manwon=0,
            floor_space=42.0,
            location_id=2,
            precision=Precision.JIBUN,
            lat=37.502,
            lon=127.025,
            sigungu="서울특별시 강남구 역삼동",
            jibun="2",
            road="테헤란로 2",
            building_name="저렴아파트",
            contract_date="2026-10-15",
        ),
        Transaction(
            housing_type=HousingType.APARTMENT,
            deal=Deal.JEONSE,
            amount_manwon=35_000,
            monthly_rent_manwon=0,
            floor_space=59.5,
            location_id=3,
            precision=Precision.JIBUN,
            lat=37.5005,
            lon=127.035,
            sigungu="서울특별시 강남구 역삼동",
            jibun="3",
            road="테헤란로 3",
            building_name="초역세권아파트",
            contract_date="2026-10-15",
        ),
        Transaction(
            housing_type=HousingType.APARTMENT,
            deal=Deal.JEONSE,
            amount_manwon=40_000,
            monthly_rent_manwon=0,
            floor_space=None,
            location_id=4,
            precision=Precision.JIBUN,
            lat=37.515,
            lon=127.055,
            sigungu="서울특별시 강남구 역삼동",
            jibun="4",
            road="테헤란로 4",
            building_name="면적미상아파트",
            contract_date="2026-10-15",
        ),
    ]


def test_streamlit_shell_manual_sort_selector_chat_sort_sync_and_commute_durations(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("optihome.ui.map.st_folium", lambda *_args, **_kwargs: {})
    work = CommuteConstraint(
        label="직장",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    tt_provider = _LocalTravelTimeProvider({1: 22, 2: 15, 3: 8, 4: None})

    with _make_test_runtime(
        tmp_path,
        transactions=_diverse_sort_transactions(),
        updates=[
            ConstraintUpdate(commute_constraints=(work,)),
            ConstraintUpdate(sort_criterion=SortCriterion.shortest_commute()),
        ],
        travel_time_provider=tt_provider,
        cache_name="sorting_shell_cache.sqlite",
    ) as runtime:
        at = AppTest.from_file(str(APP_PATH))
        at.session_state["runtime"] = runtime
        at.run(timeout=15)

        # Turn 1: initial search -> TARGET_REACHED (4 candidates) with default sort
        at.text_area[0].input("테헤란로 152까지 30분 이내")
        at.button[0].click().run(timeout=15)
        assert not at.exception
        assert (
            at.selectbox(key="ranked_results_sort_criterion").value == SortCriterion.default()
        )
        # Computed TravelTime commute durations appear on ranked candidate cards
        markdown_blob = "\n".join(m.value for m in at.markdown)
        assert "통근: 직장 8분" in markdown_blob
        assert "통근: 직장 15분" in markdown_blob

        # Manual UI sort selector -> lowestPrice
        at.selectbox(key="ranked_results_sort_criterion").select(
            SortCriterion.lowest_price()
        ).run(timeout=15)
        assert not at.exception
        state = at.session_state["wizard_state"]
        assert state.criteria.sort_criterion == SortCriterion.lowest_price()
        assert [c.location_id for c in state.last_result.candidates] == [2, 3, 4, 1]

        # Manual UI sort selector -> largestFloorSpace (None strictly last)
        at.selectbox(key="ranked_results_sort_criterion").select(
            SortCriterion.largest_floor_space()
        ).run(timeout=15)
        assert not at.exception
        state = at.session_state["wizard_state"]
        assert state.criteria.sort_criterion == SortCriterion.largest_floor_space()
        assert [c.location_id for c in state.last_result.candidates] == [1, 3, 2, 4]

        # Natural-language chat sort request -> shortestCommute syncs UI selector & re-orders
        at.text_area[0].input("최소 통근시간으로 정렬해주세요")
        at.button[0].click().run(timeout=15)
        assert not at.exception
        state = at.session_state["wizard_state"]
        assert state.criteria.sort_criterion == SortCriterion.shortest_commute()
        assert (
            at.selectbox(key="ranked_results_sort_criterion").value
            == SortCriterion.shortest_commute()
        )
        # Ordered by 8m, 15m, 22m, then missing (loc 4) strictly last
        assert [c.location_id for c in state.last_result.candidates] == [3, 2, 1, 4]


def test_streamlit_shell_shortest_commute_shows_straight_line_fallback_when_api_unavailable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("optihome.ui.map.st_folium", lambda *_args, **_kwargs: {})
    work = CommuteConstraint(
        label="직장",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    failing_tt = _LocalTravelTimeProvider(error=TravelTimeError("TravelTime down"))

    with _make_test_runtime(
        tmp_path,
        transactions=_diverse_sort_transactions(),
        updates=[ConstraintUpdate(commute_constraints=(work,))],
        travel_time_provider=failing_tt,
        cache_name="sorting_fallback_cache.sqlite",
    ) as runtime:
        at = AppTest.from_file(str(APP_PATH))
        at.session_state["runtime"] = runtime
        at.run(timeout=15)

        at.text_area[0].input("테헤란로 152까지 30분 이내")
        at.button[0].click().run(timeout=15)
        assert not at.exception

        # Switch to shortestCommute -> triggers straight-line distance fallback cleanly
        at.selectbox(key="ranked_results_sort_criterion").select(
            SortCriterion.shortest_commute()
        ).run(timeout=15)
        assert not at.exception
        state = at.session_state["wizard_state"]
        assert state.last_result is not None
        assert state.last_result.commute_minutes_estimated is True
        # loc 3 (37.5005, 127.035) is closest to dest (37.5000263, 127.0365456)
        assert state.last_result.candidates[0].location_id == 3
        assert any("직선거리" in c.value for c in at.caption)
        assert any("예상 통근(직선거리)" in m.value for m in at.markdown)


def test_streamlit_ranked_results_shows_preloaded_live_summaries_unverified_badge_and_verify_more(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_map_candidate_ids: list[list[int]] = []
    real_render_map = map_ui.render_map

    def _spy_render_map(*args: Any, **kwargs: Any) -> dict[str, Any]:
        cands = kwargs.get("candidates") or ()
        seen_map_candidate_ids.append([c.location_id for c in cands])
        return real_render_map(*args, **kwargs)

    monkeypatch.setattr("optihome.ui.map.st_folium", lambda *_args, **_kwargs: {})
    monkeypatch.setattr("optihome.ui.map.render_map", _spy_render_map)

    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    loc1_two_listings = LiveListingFetchResult(
        status=LiveListingsStatus.READY,
        listings=(
            LiveListing(
                article_id="art-1a",
                housing_type=HousingType.APARTMENT,
                deal=Deal.JEONSE,
                amount_manwon=26_000,
                floor_space_m2=59.5,
                floor_info="7/15층",
                listing_url="https://fin.land.naver.com/articles/art-1a",
            ),
            LiveListing(
                article_id="art-1b",
                housing_type=HousingType.APARTMENT,
                deal=Deal.JEONSE,
                amount_manwon=29_000,
                floor_space_m2=59.5,
                floor_info="12/15층",
                listing_url="https://fin.land.naver.com/articles/art-1b",
            ),
        ),
        fetched_at="2026-12-13T08:00:00+00:00",
    )
    provider = _CountingLiveListingProvider(
        by_location={
            1: [loc1_two_listings],
            2: [LiveListingFetchResult(status=LiveListingsStatus.UNAVAILABLE)],  # dropped!
            3: [LiveListingError("Naver temporary 503")],  # unverified badge!
            # 4 & 5 use default READY -> stops at 3 verified (1, 4, 5)!
            6: [LiveListingFetchResult(status=LiveListingsStatus.UNAVAILABLE)],  # dropped on verify-more
            # 7 uses default READY -> verified on verify-more!
        }
    )

    with _make_test_runtime(
        tmp_path,
        candidate_count=7,
        updates=[ConstraintUpdate(commute_constraints=(work,), budget_max_deposit=40_000)],
        live_listing_provider=provider,
        cache_name="live_shell_verify_more.sqlite",
    ) as runtime:
        at = AppTest.from_file(str(APP_PATH))
        at.session_state["runtime"] = runtime
        at.run(timeout=15)

        at.text_area[0].input("Work at 테헤란로 152 within 30m, deposit <= 4억")
        at.button[0].click().run(timeout=15)
        assert not at.exception
        deadline = time.monotonic() + 3.0
        while (
            at.session_state["wizard_state"].live_scan_status is LiveScanStatus.RUNNING
            and time.monotonic() < deadline
        ):
            time.sleep(0.02)
            at.run(timeout=15)

        state = at.session_state["wizard_state"]
        assert state.resolved_outcome is SearchOutcome.TARGET_REACHED
        lv = state.last_result.live_verification
        assert lv is not None
        assert [c.location_id for c in lv.verified] == [1, 4, 5, 7]
        assert [c.location_id for c in lv.unverified] == [3]
        assert lv.unchecked == ()

        # Ranked list shows verified candidates with pre-loaded summaries & unverified backfill (2 & 6 dropped)
        markdown_blob = "\n".join(m.value for m in at.markdown)
        assert "테스트아파트 1" in markdown_blob
        assert "테스트아파트 2" not in markdown_blob
        assert "테스트아파트 3" in markdown_blob
        assert "테스트아파트 6" not in markdown_blob
        assert "테스트아파트 7" in markdown_blob
        assert "실시간 매물 확인됨" in markdown_blob
        assert "**2건**" in markdown_blob
        assert "2억 6,000만원" in markdown_blob
        assert "외 1건" in markdown_blob
        assert "실시간 매물 미확인" in markdown_blob
        # Verify-more button is removed; map shows full remaining pool
        assert not any(b.key == "verify_more_live_listings" for b in at.button)
        assert seen_map_candidate_ids[-1] == [1, 4, 5, 7, 3]


def test_result_summary_html_renders_large_counts_and_korean_statuses_without_truncation() -> None:
    from optihome.app.main import _build_result_summary_html
    from optihome.domain import SearchResult

    base_candidate = Candidate(
        location_id=1,
        housing_type=HousingType.APARTMENT,
        deal=Deal.JEONSE,
        building_name="테스트아파트",
        address="서울특별시 강남구 역삼동 1",
        lat=37.505,
        lon=127.015,
        precision=Precision.JIBUN,
        latest_amount_manwon=30_000,
        latest_monthly_rent_manwon=0,
        latest_floor_space=59.5,
        latest_contract_date="2026-10-15",
        transaction_count=10,
    )
    result = SearchResult(
        resolved_constraints=(),
        required_intersection_geojson=_ISO,
        candidates=[base_candidate] * 1_234,
        total_matching_transactions=12_654,
        outcome=SearchOutcome.TOO_MANY,
    )

    expected_statuses = {
        SearchOutcome.TOO_FEW: ("후보 부족", "3곳 미만"),
        SearchOutcome.TARGET_REACHED: ("적정 범위", "3–10곳 또는 조건 입력 완료"),
        SearchOutcome.TOO_MANY: ("후보 과다", "10곳 초과"),
    }
    for outcome, (label, detail) in expected_statuses.items():
        rendered = _build_result_summary_html(result, outcome)
        assert "optihome-result-summary" in rendered
        assert "flex-wrap: wrap" in rendered
        assert "text-overflow" not in rendered
        assert "overflow: hidden" not in rendered
        assert "1,234곳" in rendered
        assert "12,654건" in rendered
        assert label in rendered
        assert detail in rendered


def test_map_header_replaces_metrics_and_wizard_input_auto_sizes_without_hint_overlay(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("optihome.ui.map.st_folium", lambda *_args, **_kwargs: {})
    wizard_ui_path = Path(__file__).resolve().parents[1] / "src" / "optihome" / "ui" / "wizard.py"
    wizard_tree = ast.parse(wizard_ui_path.read_text(encoding="utf-8"))
    text_area_calls = [
        node
        for node in ast.walk(wizard_tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "text_area"
    ]
    assert len(text_area_calls) == 1
    height_kw = next(
        (kw for kw in text_area_calls[0].keywords if kw.arg == "height"),
        None,
    )
    assert height_kw is not None
    assert isinstance(height_kw.value, ast.Constant)
    assert height_kw.value.value == "content"

    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    with _make_test_runtime(
        tmp_path,
        candidate_count=5,
        updates=[
            ConstraintUpdate(
                commute_constraints=(work,),
                budget_max_deposit=50_000,
                deals=(Deal.JEONSE,),
                housing_types=(HousingType.APARTMENT,),
                min_floor_space=59.0,
            )
        ],
        cache_name="ticket_06_ux.sqlite",
    ) as runtime:
        at = AppTest.from_file(str(APP_PATH))
        at.session_state["runtime"] = runtime
        at.run(timeout=15)
        assert not at.exception

        # InputInstructions overlay is suppressed via CSS so it never overlaps text/placeholder
        assert any(
            '[data-testid="InputInstructions"]' in h.value and "display: none" in h.value
            for h in at.html
        )

        # Multi-line submission advances the wizard cleanly (form uses clear_on_submit=True)
        multiline_reply = (
            "서울특별시 강남구 테헤란로 152까지 대중교통 30분 이내\n"
            "전세 아파트 5억 이하\n"
            "전용면적 59m² 이상"
        )
        at.text_area[0].input(multiline_reply)
        at.button[0].click().run(timeout=15)
        assert not at.exception
        state = at.session_state["wizard_state"]
        assert state.step_number == 2
        assert state.last_user_text == multiline_reply
        assert state.resolved_outcome is SearchOutcome.TARGET_REACHED

        # Cramped 3-column st.metric header is replaced by the non-truncating summary strip
        assert len(at.metric) == 0
        summary_html = next(
            (h.value for h in at.html if "optihome-result-summary" in h.value),
            None,
        )
        assert summary_html is not None
        assert "후보 단지" in summary_html
        assert "5곳" in summary_html
        assert "일치하는 실거래" in summary_html
        assert "5건" in summary_html
        assert "적정 범위" in summary_html




def test_streamlit_shows_top_10_ranked_results_on_too_many_and_too_few(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ranked candidate cards are always rendered (top 10 on TOO_MANY, 1-2 on TOO_FEW) without verify-more."""
    monkeypatch.setattr("optihome.ui.map.st_folium", lambda *_args, **_kwargs: {})
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )

    # 1. TOO_MANY (15 candidates): top 10 live cards shown immediately alongside optional narrowing prompt
    with _make_test_runtime(
        tmp_path,
        candidate_count=15,
        updates=[ConstraintUpdate(commute_constraints=(work,))],
        live_listing_provider=_CountingLiveListingProvider(),
        cache_name="too_many_display.sqlite",
    ) as runtime:
        at = AppTest.from_file(str(APP_PATH))
        at.session_state["runtime"] = runtime
        at.run(timeout=15)

        at.text_area[0].input("Work at 테헤란로 152 within 30m")
        at.button[0].click().run(timeout=15)
        deadline = time.monotonic() + 3.0
        while (
            at.session_state["wizard_state"].live_scan_status is LiveScanStatus.RUNNING
            and time.monotonic() < deadline
        ):
            time.sleep(0.02)
            at.run(timeout=15)

        assert not at.exception
        state = at.session_state["wizard_state"]
        assert state.resolved_outcome is SearchOutcome.TOO_MANY
        assert any("추천 후보 단지" in sh.value for sh in at.subheader)
        inspect_buttons = [b for b in at.button if (b.key or "").startswith("inspect_ranked_")]
        assert len(inspect_buttons) == 10
        assert not any(b.key == "verify_more_live_listings" for b in at.button)

    # 2. TOO_FEW (2 candidates): those 2 cards are still rendered immediately alongside relaxation
    with _make_test_runtime(
        tmp_path,
        candidate_count=2,
        updates=[ConstraintUpdate(commute_constraints=(work,))],
        live_listing_provider=_CountingLiveListingProvider(),
        cache_name="too_few_display.sqlite",
    ) as runtime:
        at_few = AppTest.from_file(str(APP_PATH))
        at_few.session_state["runtime"] = runtime
        at_few.run(timeout=15)

        at_few.text_area[0].input("Work at 테헤란로 152 within 30m")
        at_few.button[0].click().run(timeout=15)
        deadline = time.monotonic() + 3.0
        while (
            at_few.session_state["wizard_state"].live_scan_status is LiveScanStatus.RUNNING
            and time.monotonic() < deadline
        ):
            time.sleep(0.02)
            at_few.run(timeout=15)

        assert not at_few.exception
        few_state = at_few.session_state["wizard_state"]
        assert few_state.resolved_outcome is SearchOutcome.TOO_FEW
        assert any("추천 후보 단지" in sh.value for sh in at_few.subheader)
        inspect_buttons = [
            b for b in at_few.button if (b.key or "").startswith("inspect_ranked_")
        ]
        assert len(inspect_buttons) == 2


def test_get_active_session_preserves_in_memory_state_across_hot_reload(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Hot-reloading WizardState must not discard an in-memory session with an active live scan."""
    import optihome.app.main as main_mod

    with _make_test_runtime(
        tmp_path,
        candidate_count=5,
        live_listing_provider=_CountingLiveListingProvider(),
        cache_name="hot_reload.sqlite",
    ) as runtime:
        opened = runtime.open_session()
        fake_session_state: dict[str, object] = {
            "session_id": opened.session_id,
            "wizard_state": opened.state,
        }
        monkeypatch.setattr(main_mod.st, "session_state", fake_session_state)
        monkeypatch.setattr(main_mod, "_read_session_query_param", lambda: opened.session_id)

        # Simulate Streamlit hot-reloading WizardState so isinstance(active_state, WizardState) is False
        reloaded_cls = type("WizardState", (), {})
        monkeypatch.setattr(main_mod, "WizardState", reloaded_cls)

        open_calls = 0
        orig_open = runtime.open_session

        def _counting_open(sid: str | None = None) -> object:
            nonlocal open_calls
            open_calls += 1
            return orig_open(sid)

        monkeypatch.setattr(runtime, "open_session", _counting_open)

        sid, state = main_mod._get_active_session(runtime)
        assert sid == opened.session_id
        assert state is opened.state
        assert open_calls == 0


def test_streamlit_empty_live_results_explains_shortfall_and_allows_verify_more(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When top 50 candidates have no live listings, UI explains why and lets the user scan more."""
    monkeypatch.setattr("optihome.ui.map.st_folium", lambda *_args, **_kwargs: {})
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )

    class _LateMatchLiveProvider:
        def get_cached_listings(self, _candidate: Candidate) -> LiveListingFetchResult | None:
            return None

        def fetch_listings(
            self,
            candidate: Candidate,
            *,
            force_refresh: bool = False,
        ) -> LiveListingFetchResult:
            del force_refresh
            # First 50 candidates have no live listings; candidates 51-55 are live
            if candidate.location_id > 50:
                return LiveListingFetchResult(
                    status=LiveListingsStatus.READY,
                    listings=(
                        LiveListing(
                            article_id=f"art-{candidate.location_id}",
                            housing_type=candidate.housing_type,
                            deal=candidate.deal,
                            amount_manwon=candidate.latest_amount_manwon,
                            monthly_rent_manwon=candidate.latest_monthly_rent_manwon,
                            floor_space_m2=candidate.latest_floor_space,
                        ),
                    ),
                    fetched_at="2026-12-13T14:00:00+00:00",
                )
            return LiveListingFetchResult(status=LiveListingsStatus.UNAVAILABLE, listings=())

    with _make_test_runtime(
        tmp_path,
        candidate_count=55,
        updates=[ConstraintUpdate(commute_constraints=(work,))],
        live_listing_provider=_LateMatchLiveProvider(),
        cache_name="empty_live_verify_more.sqlite",
    ) as runtime:
        at = AppTest.from_file(str(APP_PATH))
        at.session_state["runtime"] = runtime
        at.run(timeout=15)

        at.text_area[0].input("Work at 테헤란로 152 within 30m")
        at.button[0].click().run(timeout=15)
        deadline = time.monotonic() + 5.0
        while (
            at.session_state["wizard_state"].live_scan_status is LiveScanStatus.RUNNING
            and time.monotonic() < deadline
        ):
            time.sleep(0.02)
            at.run(timeout=15)

        assert not at.exception
        # Explicit empty-state explanation is shown
        assert any("실시간 매물을 확인했으나" in info.value and "50" in info.value for info in at.info)
        # Verify-more button is available because unchecked candidates remain
        verify_more_btn = next(
            (b for b in at.button if b.key == "verify_more_live_listings"),
            None,
        )
        assert verify_more_btn is not None

        verify_more_btn.click().run(timeout=15)
        assert not at.exception
        inspect_buttons = [b for b in at.button if (b.key or "").startswith("inspect_ranked_")]
        assert len(inspect_buttons) == 3
