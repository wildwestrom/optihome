"""Tests for wizard session serialization, SQLite persistence, restoration, and recovery."""

from __future__ import annotations

import json
import math
import time
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from shapely.geometry import Point, shape
from streamlit.testing.v1 import AppTest

from optihome.adapters import SqliteApiCache, SqliteSessionStore
from optihome.app.live_scan import LiveScanStatus
from optihome.app.runtime import OptiHomeRuntime
from optihome.app.session import (
    SCHEMA_VERSION,
    SessionSerializationError,
    WizardSession,
    deserialize_wizard_state,
    generate_session_id,
    serialize_wizard_state,
)
from optihome.app.wizard import WizardController, WizardState
from optihome.domain import (
    Budget,
    Candidate,
    CommuteConstraint,
    ConstraintUpdate,
    Deal,
    ErrorDiagnostics,
    GeocodedLocation,
    GeoPoint,
    HousingType,
    LiveListing,
    LiveListingFetchResult,
    LiveListingsState,
    LiveListingsStatus,
    LiveVerificationResult,
    NeighborhoodAssessment,
    NeighborhoodAssessmentState,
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
    ResolvedCommuteConstraint,
    SearchCriteria,
    SearchOutcome,
    SearchResult,
    SortCriterion,
    Transaction,
    TransportMode,
    candidate_key,
)
from optihome.ports import SessionStore

_SAMPLE_POLYGON: dict[str, Any] = {
    "type": "Polygon",
    "coordinates": [
        [
            [127.01, 37.49],
            [127.06, 37.49],
            [127.06, 37.53],
            [127.01, 37.53],
            [127.01, 37.49],
        ]
    ],
}


def _rich_wizard_state() -> WizardState:
    work = CommuteConstraint(
        label="직장",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
        transport_mode=TransportMode.PUBLIC_TRANSPORT,
    )
    gym = CommuteConstraint(
        label="헬스장",
        destination_query="강남역",
        max_travel_minutes=15,
        priority=Priority.PREFERRED,
        transport_mode=TransportMode.WALKING,
    )
    criteria = SearchCriteria(
        commute_constraints=(work, gym),
        budget=Budget(max_sale=95_000, max_deposit=50_000, max_monthly_rent=120),
        housing_types=(HousingType.APARTMENT, HousingType.OFFICETEL),
        deals=(Deal.JEONSE, Deal.WOLSE),
        min_floor_space=59.5,
    )
    relaxed_work = CommuteConstraint(
        label="직장",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=45,
        priority=Priority.REQUIRED,
        transport_mode=TransportMode.PUBLIC_TRANSPORT,
    )
    relaxed_criteria = SearchCriteria(
        commute_constraints=(relaxed_work, gym),
        budget=criteria.budget,
        housing_types=criteria.housing_types,
        deals=criteria.deals,
        min_floor_space=criteria.min_floor_space,
    )
    cand1 = Candidate(
        location_id=101,
        housing_type=HousingType.APARTMENT,
        deal=Deal.JEONSE,
        precision=Precision.ROAD_ADDR,
        transaction_count=7,
        lat=37.5000263,
        lon=127.0365456,
        address="서울특별시 강남구 역삼동 123",
        building_name="래미안 역삼",
        latest_amount_manwon=48_000,
        latest_monthly_rent_manwon=0,
        latest_floor_space=59.84,
        latest_contract_date="2026-10-15",
        matched_preferred=("헬스장",),
    )
    cand2 = Candidate(
        location_id=202,
        housing_type=HousingType.OFFICETEL,
        deal=Deal.WOLSE,
        precision=Precision.DONG,
        transaction_count=2,
        lat=37.5045,
        lon=127.0412,
        address="서울특별시 강남구 역삼동 456",
        building_name=None,
        latest_amount_manwon=5_000,
        latest_monthly_rent_manwon=110,
        latest_floor_space=None,
        latest_contract_date="2026-10-01",
        matched_preferred=(),
    )
    resolved = (
        ResolvedCommuteConstraint(
            constraint=work,
            destination=GeocodedLocation(
                query="서울특별시 강남구 테헤란로 152",
                lat=37.5000263,
                lon=127.0365456,
                road_address="서울특별시 강남구 테헤란로 152",
                jibun_address="서울특별시 강남구 역삼동 737",
            ),
            isochrone_geojson=_SAMPLE_POLYGON,
        ),
    )
    result = SearchResult(
        resolved_constraints=resolved,
        required_intersection_geojson=_SAMPLE_POLYGON,
        preferred_overlap_geojson=_SAMPLE_POLYGON,
        candidates=[cand1, cand2],
        outcome=SearchOutcome.TOO_FEW,
        total_matching_transactions=9,
    )
    attempt = RelaxationAttempt(
        original_criteria=criteria,
        relaxed_criteria=relaxed_criteria,
        actions_applied=(RelaxationAction.EXPAND_COMMUTE,),
        descriptions=("필수 통근 시간 확대 (직장: 30분 → 45분)",),
        mode=RelaxationMode.PROPOSE,
        result=result,
        original_count=1,
        additional_candidates=1,
        run_id="run-rich-1",
        step_number=3,
        duration_ms=123.45,
    )
    listing = LiveListing(
        article_id="art-101",
        housing_type=HousingType.APARTMENT,
        deal=Deal.JEONSE,
        amount_manwon=47_000,
        monthly_rent_manwon=0,
        floor_space_m2=59.84,
        floor_info="12/20층",
        building_name="래미안 역삼",
        complex_id="cpx-101",
        listing_url="https://new.land.naver.com/articles/art-101",
        broker_office="강남공인중개사",
        feature="남향, 역세권",
    )
    return WizardState(
        criteria=criteria,
        answered_topics=frozenset({QuestionTopic.COMMUTE, QuestionTopic.BUDGET, QuestionTopic.DEAL}),
        current_topic=QuestionTopic.FLOOR_SPACE,
        current_prompt="선호하시는 최소 전용면적이 있으신가요?",
        step_number=3,
        last_result=result,
        resolved_outcome=SearchOutcome.TOO_FEW,
        run_id="run-rich-1",
        last_user_text="강남 테헤란로 30분, 전세 5억 이하",
        error_message=None,
        locked_relaxations=frozenset({RelaxationAction.INCREASE_BUDGET}),
        relaxation_status=RelaxationStatus.READY,
        relaxation_job_id=None,
        pending_relaxation=attempt,
        relaxation_error=None,
        selected_candidate_key=candidate_key(cand1),
        neighborhood_assessment=NeighborhoodAssessmentState(
            status=NeighborhoodAssessmentStatus.READY,
            assessment=NeighborhoodAssessment(
                summary="교통이 매우 편리한 역세권 단지입니다.",
                highlights=("2호선 역삼역 도보 5분", "편의시설 밀집"),
                concerns=("출퇴근 시간대 도로 혼잡",),
            ),
        ),
        live_listings=LiveListingsState(
            status=LiveListingsStatus.READY,
            listings=(listing,),
            total_cached_count=3,
            fetched_at="2026-12-13T08:00:00+00:00",
            cache_hit=True,
        ),
    )


def test_generate_session_id_returns_short_url_safe_unique_tokens() -> None:
    ids = {generate_session_id() for _ in range(50)}
    assert len(ids) == 50
    for sid in ids:
        assert 8 <= len(sid) <= 16
        assert sid.isalnum()


def test_wizard_state_round_trip_initial_and_rich_state() -> None:
    initial = WizardController.initial_state(run_id="run-init-1")
    restored_initial = deserialize_wizard_state(serialize_wizard_state(initial))
    assert restored_initial == initial

    rich = _rich_wizard_state()
    payload = serialize_wizard_state(rich)
    decoded = json.loads(payload)
    assert decoded["schema_version"] == SCHEMA_VERSION

    restored_rich = deserialize_wizard_state(payload)
    assert restored_rich == rich
    assert restored_rich.last_result is not None
    assert restored_rich.last_result.preferred_overlap_geojson == _SAMPLE_POLYGON

    # Older v1 snapshots without preferred_overlap_geojson, sort_criterion, commute_minutes,
    # or commute_minutes_estimated deserialize cleanly to backward-compatible defaults.
    legacy_doc = json.loads(payload)
    legacy_doc["state"]["criteria"].pop("sort_criterion", None)
    legacy_doc["state"]["last_result"].pop("preferred_overlap_geojson", None)
    legacy_doc["state"]["last_result"].pop("commute_minutes_estimated", None)
    legacy_doc["state"]["last_result"].pop("live_verification", None)
    legacy_doc["state"]["last_result"].pop("live_listings_by_candidate", None)
    for cand_obj in legacy_doc["state"]["last_result"]["candidates"]:
        cand_obj.pop("commute_minutes", None)
    restored_legacy = deserialize_wizard_state(json.dumps(legacy_doc))
    assert restored_legacy.criteria.sort_criterion == SortCriterion.default()
    assert restored_legacy.last_result is not None
    assert restored_legacy.last_result.preferred_overlap_geojson is None
    assert restored_legacy.last_result.commute_minutes_estimated is False
    assert restored_legacy.last_result.live_verification is None
    assert restored_legacy.last_result.live_listings_by_candidate == {}
    assert restored_legacy.last_result.candidates[0].commute_minutes == ()

    # Round-trip explicit sort_criterion, commute_minutes, live_verification, and pre-loaded listings
    assert rich.last_result is not None
    cand0 = rich.last_result.candidates[0]
    cand1 = rich.last_result.candidates[1]
    verified_state = replace(
        rich,
        criteria=replace(rich.criteria, sort_criterion=SortCriterion.shortest_commute("직장")),
        last_result=replace(
            rich.last_result,
            candidates=[
                replace(cand0, commute_minutes=(("직장", 18), ("헬스장", 9))),
                *rich.last_result.candidates[1:],
            ],
            commute_minutes_estimated=True,
            live_verification=LiveVerificationResult(
                verified=(cand0,),
                unverified=(cand1,),
                unchecked=(),
                scanned_count=3,
            ),
            live_listings_by_candidate={
                candidate_key(cand0): rich.live_listings,
                candidate_key(cand1): LiveListingsState(
                    status=LiveListingsStatus.FAILED,
                    error="Naver timeout",
                ),
            },
        ),
    )
    restored_sorted = deserialize_wizard_state(serialize_wizard_state(verified_state))
    assert restored_sorted == verified_state
    assert restored_sorted.criteria.sort_criterion == SortCriterion.shortest_commute("직장")
    assert restored_sorted.last_result is not None
    assert restored_sorted.last_result.candidates[0].commute_minutes == (("직장", 18), ("헬스장", 9))
    assert restored_sorted.last_result.commute_minutes_estimated is True
    assert restored_sorted.last_result.live_verification is not None
    assert restored_sorted.last_result.live_verification.scanned_count == 3
    assert restored_sorted.last_result.live_listings_by_candidate[candidate_key(cand1)].status is (
        LiveListingsStatus.FAILED
    )


def test_wizard_state_round_trip_preserves_none_vs_empty_criteria_and_normalizes_nan() -> None:
    state = WizardState(
        criteria=SearchCriteria(
            commute_constraints=(),
            budget=Budget(),
            housing_types=(),
            deals=None,
            min_floor_space=math.nan,
        ),
        answered_topics=frozenset(),
        current_topic=QuestionTopic.COMMUTE,
        current_prompt="Prompt",
        step_number=1,
        last_result=SearchResult(
            resolved_constraints=(),
            required_intersection_geojson=None,
            candidates=[
                Candidate(
                    location_id=1,
                    housing_type=HousingType.VILLA,
                    deal=Deal.SALE,
                    precision=Precision.JIBUN,
                    transaction_count=1,
                    latest_floor_space=math.nan,
                )
            ],
            outcome=SearchOutcome.TOO_FEW,
            total_matching_transactions=1,
        ),
        resolved_outcome=SearchOutcome.TOO_FEW,
        run_id="run-edge-1",
    )

    restored = deserialize_wizard_state(serialize_wizard_state(state))
    assert restored.criteria.housing_types == ()
    assert restored.criteria.deals is None
    assert restored.criteria.min_floor_space is None
    assert restored.last_result is not None
    assert restored.last_result.candidates[0].latest_floor_space is None


def test_wizard_state_serialization_normalizes_running_relaxation_and_omits_ephemeral_diagnostics() -> None:
    base = WizardController.initial_state(run_id="run-ephemeral-1")
    in_flight = WizardState(
        criteria=base.criteria,
        answered_topics=base.answered_topics,
        current_topic=None,
        current_prompt=base.current_prompt,
        step_number=2,
        last_result=None,
        resolved_outcome=SearchOutcome.TOO_FEW,
        run_id=base.run_id,
        relaxation_status=RelaxationStatus.RUNNING,
        relaxation_job_id=42,
        error_diagnostics=ErrorDiagnostics(
            error_type="RuntimeError",
            error_module="builtins",
            message="transient",
            traceback="...",
        ),
    )

    restored = deserialize_wizard_state(serialize_wizard_state(in_flight))
    assert restored.relaxation_status is RelaxationStatus.IDLE
    assert restored.relaxation_job_id is None
    assert restored.error_diagnostics is None


@pytest.mark.parametrize(
    "bad_payload",
    [
        "not-valid-json",
        "[]",
        json.dumps({"schema_version": 999, "state": {}}),
        json.dumps({"schema_version": True, "state": {}}),
        json.dumps({"schema_version": SCHEMA_VERSION, "state": "not-a-dict"}),
    ],
)
def test_deserialize_rejects_malformed_envelopes(bad_payload: str) -> None:
    with pytest.raises(SessionSerializationError):
        deserialize_wizard_state(bad_payload)


def test_deserialize_rejects_corrupted_fields_and_invariant_violations() -> None:
    valid_doc = json.loads(serialize_wizard_state(_rich_wizard_state()))

    # Unsupported housing_type (e.g., legacy removed 'detached')
    bad_housing = json.loads(json.dumps(valid_doc))
    bad_housing["state"]["criteria"]["housing_types"] = ["detached"]
    with pytest.raises(SessionSerializationError):
        deserialize_wizard_state(json.dumps(bad_housing))

    # Boolean masquerading as int for step_number
    bad_step = json.loads(json.dumps(valid_doc))
    bad_step["state"]["step_number"] = True
    with pytest.raises(SessionSerializationError):
        deserialize_wizard_state(json.dumps(bad_step))

    # READY neighborhood assessment without assessment object
    bad_assessment = json.loads(json.dumps(valid_doc))
    bad_assessment["state"]["neighborhood_assessment"] = {
        "status": "ready",
        "assessment": None,
        "error": None,
    }
    with pytest.raises(SessionSerializationError):
        deserialize_wizard_state(json.dumps(bad_assessment))

    # FAILED live listings without error message
    bad_listings = json.loads(json.dumps(valid_doc))
    bad_listings["state"]["live_listings"] = {
        "status": "failed",
        "listings": [],
        "total_cached_count": 0,
        "fetched_at": None,
        "cache_hit": False,
        "error": None,
    }
    with pytest.raises(SessionSerializationError):
        deserialize_wizard_state(json.dumps(bad_listings))

    # READY relaxation status without pending_relaxation
    bad_relax = json.loads(json.dumps(valid_doc))
    bad_relax["state"]["relaxation_status"] = "ready"
    bad_relax["state"]["pending_relaxation"] = None
    with pytest.raises(SessionSerializationError):
        deserialize_wizard_state(json.dumps(bad_relax))


def test_sqlite_session_store_persists_upserts_deletes_and_coexists_with_api_cache(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "nested" / "sessions.sqlite"
    store = SqliteSessionStore(db_path)
    assert isinstance(store, SessionStore)
    assert store.load("missing") is None
    assert store.load("   ") is None

    payload_v1 = serialize_wizard_state(WizardController.initial_state(run_id="run-1"))
    payload_v2 = serialize_wizard_state(_rich_wizard_state())

    store.save("sess-a", payload_v1)
    store.save("sess-b", payload_v2)

    # Separate instance reads persisted state from SQLite
    reopened = SqliteSessionStore(db_path)
    assert reopened.load("sess-a") == payload_v1
    assert reopened.load("sess-b") == payload_v2

    # Upsert replaces payload without affecting other sessions
    reopened.save("sess-a", payload_v2)
    assert store.load("sess-a") == payload_v2
    assert store.load("sess-b") == payload_v2

    # Delete removes target session only and is idempotent
    store.delete("sess-a")
    store.delete("sess-a")
    assert reopened.load("sess-a") is None
    assert reopened.load("sess-b") == payload_v2

    # Coexists cleanly with SqliteApiCache on the same SQLite database file
    api_cache = SqliteApiCache(db_path)
    api_cache.set("geocode", "gangnam", {"lat": 37.5, "lon": 127.0})
    assert api_cache.get("geocode", "gangnam") == {"lat": 37.5, "lon": 127.0}
    assert reopened.load("sess-b") == payload_v2

    with pytest.raises(ValueError, match="non-empty"):
        store.save("   ", payload_v1)


class _StubGeocoder:
    def geocode(self, query: str) -> GeocodedLocation | None:
        return GeocodedLocation(
            query=query,
            lat=37.5000263,
            lon=127.0365456,
            road_address="서울특별시 강남구 테헤란로 152",
        )


class _StubIsochrone:
    def get_isochrone(
        self,
        point: GeoPoint,
        max_travel_minutes: int,
        transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT,
    ) -> dict[str, Any]:
        return dict(_SAMPLE_POLYGON)


class _StubHousingRepo:
    def __init__(self, count: int = 5) -> None:
        self._txs = [
            Transaction(
                housing_type=HousingType.APARTMENT,
                deal=Deal.JEONSE,
                amount_manwon=35_000,
                monthly_rent_manwon=0,
                floor_space=59.5,
                location_id=i,
                precision=Precision.ROAD_ADDR,
                lat=37.505,
                lon=127.02 + i * 0.001,
                sigungu="서울특별시 강남구 역삼동",
                jibun=f"{i}",
                road=f"테헤란로 {i}",
                building_name=f"테스트아파트 {i}",
                contract_date="2026-10-15",
            )
            for i in range(1, count + 1)
        ]

    def query_transactions_in_area(
        self,
        area_geojson: Mapping[str, Any],
        *,
        housing_types: Sequence[HousingType] | None = None,
        deals: Sequence[Deal] | None = None,
    ) -> list[Transaction]:
        return [
            tx
            for tx in self._txs
            if (housing_types is None or tx.housing_type in housing_types)
            and (deals is None or tx.deal in deals)
        ]


class _StubLLM:
    def __init__(self, updates: Sequence[ConstraintUpdate] = ()) -> None:
        self._updates = list(updates)

    def parse_constraints(
        self,
        user_text: str,
        *,
        current_criteria: SearchCriteria,
        current_topic: QuestionTopic | None,
    ) -> ConstraintUpdate:
        if not self._updates:
            return ConstraintUpdate()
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
        return f"Prompt(topic={topic}, outcome={outcome}, count={candidate_count})"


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
        return RelaxationDecision(action=available_actions[0], mode=RelaxationMode.PROPOSE)


class _StubAssessor:
    def assess(
        self,
        candidate: Candidate,
        *,
        criteria: SearchCriteria,
    ) -> NeighborhoodAssessment | None:
        return NeighborhoodAssessment(
            summary=f"Summary for {candidate.building_name}",
            highlights=("역세권",),
            concerns=("출퇴근 혼잡",),
        )


class _StubLiveListingProvider:
    def fetch_listings(
        self,
        candidate: Candidate,
        *,
        force_refresh: bool = False,
    ) -> LiveListingFetchResult:
        return LiveListingFetchResult(
            status=LiveListingsStatus.READY,
            listings=(
                LiveListing(
                    article_id=f"art-{candidate.location_id}",
                    housing_type=candidate.housing_type,
                    deal=candidate.deal,
                    amount_manwon=34_000,
                    floor_space_m2=59.5,
                    floor_info="10/15층",
                    listing_url=f"https://new.land.naver.com/articles/art-{candidate.location_id}",
                ),
            ),
            fetched_at="2026-12-13T08:10:00+00:00",
        )


def _make_runtime(
    tmp_path: Path,
    *,
    session_db_path: Path | None = None,
    updates: Sequence[ConstraintUpdate] = (),
) -> OptiHomeRuntime:
    return OptiHomeRuntime(
        cache_path=tmp_path / "runtime_cache.sqlite",
        session_db_path=session_db_path,
        geocoder=_StubGeocoder(),
        isochrone_provider=_StubIsochrone(),
        housing_repo=_StubHousingRepo(5),
        llm=_StubLLM(updates=updates),
        classifier=_StubClassifier(),
        neighborhood_assessor=_StubAssessor(),
        live_listing_provider=_StubLiveListingProvider(),
    )


def test_runtime_open_save_restore_recover_and_start_new_session(tmp_path: Path) -> None:
    session_db = tmp_path / "sessions.sqlite"
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )

    with _make_runtime(
        tmp_path,
        session_db_path=session_db,
        updates=[
            ConstraintUpdate(
                commute_constraints=(work,),
                budget_max_deposit=50_000,
                deals=(Deal.JEONSE,),
                housing_types=(HousingType.APARTMENT,),
                min_floor_space=59.0,
            )
        ],
    ) as rt1:
        opened = rt1.open_session(None)
        assert isinstance(opened, WizardSession)
        assert not opened.restored
        assert opened.session_id

        state = rt1.submit_reply(opened.state, "강남 테헤란로 30분 전세 아파트 5억 59m²")
        assert state.last_result is not None
        chosen_key = candidate_key(state.last_result.candidates[0])
        state = rt1.select_candidate(state, chosen_key)
        state = rt1.assess_neighborhood(state)
        state = rt1.fetch_live_listings(state)
        rt1.save_session(opened.session_id, state)

    # Restore from a brand-new runtime pointed at the same SQLite DB
    with _make_runtime(tmp_path, session_db_path=session_db) as rt2:
        restored = rt2.open_session(opened.session_id)
        assert restored.restored
        assert restored.session_id == opened.session_id
        assert restored.state.run_id == state.run_id
        assert restored.state.criteria == state.criteria
        assert restored.state.current_prompt == state.current_prompt
        assert restored.state.last_user_text == state.last_user_text
        assert restored.state.selected_candidate_key == chosen_key
        assert restored.state.neighborhood_assessment == state.neighborhood_assessment
        assert restored.state.live_listings == state.live_listings
        assert restored.state.last_result is not None
        assert len(restored.state.last_result.candidates) == 5

        # Unknown session ID falls back gracefully to a fresh session with a new ID
        unknown = rt2.open_session("does-not-exist")
        assert not unknown.restored
        assert unknown.session_id != "does-not-exist"
        assert unknown.state.step_number == 1
        assert unknown.state.last_result is None

        # Corrupted session payload in SQLite falls back gracefully without crashing
        rt2.session_store.save("corrupt-id", "{bad json!!!")
        recovered = rt2.open_session("corrupt-id")
        assert not recovered.restored
        assert recovered.session_id != "corrupt-id"
        assert recovered.state.step_number == 1

        # start_new_session rotates both session_id and run_id and persists clean state
        fresh = rt2.start_new_session(restored.state, previous_session_id=restored.session_id)
        assert not fresh.restored
        assert fresh.session_id != restored.session_id
        assert fresh.state.run_id != restored.state.run_id
        assert fresh.state.step_number == 1
        assert fresh.state.last_result is None
        reloaded_fresh = rt2.open_session(fresh.session_id)
        assert reloaded_fresh.restored
        assert reloaded_fresh.state == fresh.state

    with pytest.raises(ValueError, match="session_store"):
        OptiHomeRuntime(
            cache_path=tmp_path / "err.sqlite",
            session_db_path=session_db,
            session_store=SqliteSessionStore(session_db),
        )


APP_PATH = Path(__file__).resolve().parents[1] / "src" / "optihome" / "app" / "main.py"


def _rect_poly(min_lon: float, max_lon: float) -> dict[str, Any]:
    return {
        "type": "Polygon",
        "coordinates": [
            [
                [min_lon, 37.49],
                [max_lon, 37.49],
                [max_lon, 37.53],
                [min_lon, 37.53],
                [min_lon, 37.49],
            ]
        ],
    }


class _PolygonIsochrone:
    def __init__(self, polygons_by_minutes: Mapping[int, dict[str, Any]]) -> None:
        self._polygons = dict(polygons_by_minutes)

    def get_isochrone(
        self,
        point: GeoPoint,
        max_travel_minutes: int,
        transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT,
    ) -> dict[str, Any]:
        return dict(self._polygons.get(max_travel_minutes, _SAMPLE_POLYGON))


class _SpatialHousingRepo(_StubHousingRepo):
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
            for tx in self._txs
            if polygon.contains(Point(tx.lon, tx.lat))
            and (housing_types is None or tx.housing_type in housing_types)
            and (deals is None or tx.deal in deals)
        ]


class _CountingAssessor(_StubAssessor):
    def __init__(self) -> None:
        self.calls: list[int] = []

    def assess(
        self,
        candidate: Candidate,
        *,
        criteria: SearchCriteria,
    ) -> NeighborhoodAssessment | None:
        self.calls.append(candidate.location_id)
        return super().assess(candidate, criteria=criteria)


class _CountingLiveListings(_StubLiveListingProvider):
    def __init__(self) -> None:
        self.calls: list[tuple[int, bool]] = []

    def fetch_listings(
        self,
        candidate: Candidate,
        *,
        force_refresh: bool = False,
    ) -> LiveListingFetchResult:
        self.calls.append((candidate.location_id, force_refresh))
        return super().fetch_listings(candidate, force_refresh=force_refresh)


class _RelaxationLLM(_StubLLM):
    def __init__(
        self,
        *,
        updates: Sequence[ConstraintUpdate] = (),
        feedbacks: Sequence[RelaxationFeedback] = (),
    ) -> None:
        super().__init__(updates=updates)
        self._feedbacks = list(feedbacks)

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
                f"완화 추천: +{relaxation.additional_candidates}곳 추가 (총 {candidate_count}곳)"
            )
        return super().generate_prompt(
            topic=topic,
            outcome=outcome,
            criteria=criteria,
            candidate_count=candidate_count,
            last_user_text=last_user_text,
            relaxation=relaxation,
        )


def test_streamlit_boot_without_session_param_mints_session_id_in_url(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("optihome.ui.map.st_folium", lambda *_args, **_kwargs: {})
    session_db = tmp_path / "boot_sessions.sqlite"

    with _make_runtime(tmp_path, session_db_path=session_db) as runtime:
        at = AppTest.from_file(str(APP_PATH))
        at.session_state["runtime"] = runtime
        at.run(timeout=15)

        assert not at.exception
        session_id = at.query_params.get("session")
        assert isinstance(session_id, str) and len(session_id) >= 8
        assert runtime.load_session(session_id) == at.session_state["wizard_state"]


def test_streamlit_refresh_restores_conversation_criteria_results_and_inspection_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("optihome.ui.map.st_folium", lambda *_args, **_kwargs: {})
    session_db = tmp_path / "refresh_sessions.sqlite"
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    assessor1 = _CountingAssessor()
    listings1 = _CountingLiveListings()

    with OptiHomeRuntime(
        cache_path=tmp_path / "refresh_cache_1.sqlite",
        session_db_path=session_db,
        geocoder=_StubGeocoder(),
        isochrone_provider=_StubIsochrone(),
        housing_repo=_StubHousingRepo(5),
        llm=_StubLLM(
            updates=[
                ConstraintUpdate(
                    commute_constraints=(work,),
                    budget_max_deposit=50_000,
                    deals=(Deal.JEONSE,),
                    housing_types=(HousingType.APARTMENT,),
                    min_floor_space=59.0,
                )
            ]
        ),
        classifier=_StubClassifier(),
        neighborhood_assessor=assessor1,
        live_listing_provider=listings1,
    ) as rt1:
        at = AppTest.from_file(str(APP_PATH))
        at.session_state["runtime"] = rt1
        at.run(timeout=15)
        session_id = at.query_params.get("session")
        assert isinstance(session_id, str) and session_id

        at.text_area[0].input("강남 테헤란로 30분 전세 아파트 5억 59m²")
        at.button[0].click().run(timeout=15)
        assert not at.exception
        deadline = time.monotonic() + 3.0
        while (
            at.session_state["wizard_state"].live_scan_status is LiveScanStatus.RUNNING
            and time.monotonic() < deadline
        ):
            time.sleep(0.02)
            at.run(timeout=15)

        target = at.session_state["wizard_state"].last_result.candidates[1]
        btn_key = (
            f"inspect_ranked_{target.location_id}_{target.housing_type.value}_{target.deal.value}"
        )
        next(b for b in at.button if b.key == btn_key).click().run(timeout=15)
        assert not at.exception

        next(b for b in at.button if b.label == "주변 환경 분석 생성").click().run(timeout=15)
        assert not at.exception

        saved_state = at.session_state["wizard_state"]
        assert saved_state.live_listings.status is LiveListingsStatus.READY
        assert assessor1.calls == [target.location_id]
        # All 5 candidates (<= target 10) were live-verified during the initial search without extra clicks
        assert listings1.calls == [(1, False), (2, False), (3, False), (4, False), (5, False)]

    # Simulate a full browser refresh with a brand-new AppTest and brand-new runtime instance
    assessor2 = _CountingAssessor()
    listings2 = _CountingLiveListings()
    with OptiHomeRuntime(
        cache_path=tmp_path / "refresh_cache_2.sqlite",
        session_db_path=session_db,
        geocoder=_StubGeocoder(),
        isochrone_provider=_StubIsochrone(),
        housing_repo=_StubHousingRepo(5),
        llm=_StubLLM(),
        classifier=_StubClassifier(),
        neighborhood_assessor=assessor2,
        live_listing_provider=listings2,
    ) as rt2:
        at_refreshed = AppTest.from_file(str(APP_PATH))
        at_refreshed.session_state["runtime"] = rt2
        at_refreshed.query_params["session"] = session_id
        at_refreshed.run(timeout=15)

        assert not at_refreshed.exception
        assert at_refreshed.query_params.get("session") == session_id
        restored = at_refreshed.session_state["wizard_state"]
        assert restored.run_id == saved_state.run_id
        assert restored.step_number == saved_state.step_number
        assert restored.current_prompt == saved_state.current_prompt
        assert restored.last_user_text == saved_state.last_user_text
        assert restored.criteria == saved_state.criteria
        assert restored.resolved_outcome is SearchOutcome.TARGET_REACHED
        assert restored.selected_candidate_key == candidate_key(target)
        assert restored.neighborhood_assessment == saved_state.neighborhood_assessment
        assert restored.live_listings == saved_state.live_listings

        assert any(
            "optihome-result-summary" in h.value and "후보 단지" in h.value and "5곳" in h.value
            for h in at_refreshed.html
        )
        assert any(target.building_name in sh.value for sh in at_refreshed.subheader)
        assert any(f"Summary for {target.building_name}" in md.value for md in at_refreshed.markdown)
        assert any("3억 4,000만원" in md.value for md in at_refreshed.markdown)
        assert assessor2.calls == []
        assert listings2.calls == []

        # Closing the inspection card persists cleared selection across refresh
        next(b for b in at_refreshed.button if b.label == "닫기").click().run(timeout=15)
        assert not at_refreshed.exception
        reloaded_closed = rt2.load_session(session_id)
        assert reloaded_closed is not None
        assert reloaded_closed.selected_candidate_key is None


def test_streamlit_refresh_restores_completed_relaxation_and_allows_continuing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("optihome.ui.map.st_folium", lambda *_args, **_kwargs: {})
    session_db = tmp_path / "relax_sessions.sqlite"
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=10,
        priority=Priority.REQUIRED,
    )
    polygons = {
        10: _rect_poly(127.0205, 127.0215),  # matches only tx 1 (lon=127.021)
        25: _rect_poly(127.0205, 127.0265),  # matches all 5 (127.021..127.025)
    }

    with OptiHomeRuntime(
        cache_path=tmp_path / "relax_cache_1.sqlite",
        session_db_path=session_db,
        geocoder=_StubGeocoder(),
        isochrone_provider=_PolygonIsochrone(polygons),
        housing_repo=_SpatialHousingRepo(5),
        llm=_RelaxationLLM(
            updates=[ConstraintUpdate(commute_constraints=(work,), budget_max_deposit=40_000)],
        ),
        classifier=_StubClassifier(),
        neighborhood_assessor=_StubAssessor(),
        live_listing_provider=_StubLiveListingProvider(),
    ) as rt1:
        at = AppTest.from_file(str(APP_PATH))
        at.session_state["runtime"] = rt1
        at.run(timeout=15)
        session_id = at.query_params.get("session")
        assert isinstance(session_id, str) and session_id

        at.text_area[0].input("강남 테헤란로 10분 전세 4억")
        at.button[0].click().run(timeout=15)
        assert not at.exception

        deadline = time.monotonic() + 3.0
        while (
            at.session_state["wizard_state"].relaxation_status is RelaxationStatus.RUNNING
            and time.monotonic() < deadline
        ):
            time.sleep(0.02)
            at.run(timeout=15)

        assert not at.exception
        assert at.session_state["wizard_state"].relaxation_status is RelaxationStatus.READY
        assert at.session_state["wizard_state"].pending_relaxation is not None

    # Refresh into a fresh runtime and accept the persisted relaxation proposal
    with OptiHomeRuntime(
        cache_path=tmp_path / "relax_cache_2.sqlite",
        session_db_path=session_db,
        geocoder=_StubGeocoder(),
        isochrone_provider=_PolygonIsochrone(polygons),
        housing_repo=_SpatialHousingRepo(5),
        llm=_RelaxationLLM(feedbacks=[RelaxationFeedback(accept_relaxed=True)]),
        classifier=_StubClassifier(),
        neighborhood_assessor=_StubAssessor(),
        live_listing_provider=_StubLiveListingProvider(),
    ) as rt2:
        at_refreshed = AppTest.from_file(str(APP_PATH))
        at_refreshed.session_state["runtime"] = rt2
        at_refreshed.query_params["session"] = session_id
        at_refreshed.run(timeout=15)

        assert not at_refreshed.exception
        restored = at_refreshed.session_state["wizard_state"]
        assert restored.relaxation_status is RelaxationStatus.READY
        assert restored.pending_relaxation is not None
        assert any("+4" in info.value for info in at_refreshed.info)

        at_refreshed.text_area[0].input("수락")
        at_refreshed.button[0].click().run(timeout=15)
        assert not at_refreshed.exception
        accepted = at_refreshed.session_state["wizard_state"]
        assert accepted.resolved_outcome is SearchOutcome.TARGET_REACHED
        assert accepted.pending_relaxation is None
        persisted_after_accept = rt2.load_session(session_id)
        assert persisted_after_accept is not None
        assert persisted_after_accept.criteria == accepted.criteria
        assert persisted_after_accept.resolved_outcome is SearchOutcome.TARGET_REACHED
        assert persisted_after_accept.pending_relaxation is None
        assert persisted_after_accept.last_result is not None
        assert len(persisted_after_accept.last_result.candidates) == 5


def test_streamlit_unknown_and_corrupted_session_params_recover_gracefully(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("optihome.ui.map.st_folium", lambda *_args, **_kwargs: {})
    session_db = tmp_path / "recover_sessions.sqlite"

    with _make_runtime(tmp_path, session_db_path=session_db) as runtime:
        # 1. Unknown session ID
        at_unknown = AppTest.from_file(str(APP_PATH))
        at_unknown.session_state["runtime"] = runtime
        at_unknown.query_params["session"] = "unknown-id-999"
        at_unknown.run(timeout=15)

        assert not at_unknown.exception
        recovered_id = at_unknown.query_params.get("session")
        assert isinstance(recovered_id, str) and recovered_id
        assert recovered_id != "unknown-id-999"
        assert at_unknown.session_state["wizard_state"].step_number == 1
        assert at_unknown.session_state["wizard_state"].last_result is None

        # 2. Corrupted SQLite row
        runtime.session_store.save("corrupted-id", "{invalid json")
        at_corrupt = AppTest.from_file(str(APP_PATH))
        at_corrupt.session_state["runtime"] = runtime
        at_corrupt.query_params["session"] = "corrupted-id"
        at_corrupt.run(timeout=15)

        assert not at_corrupt.exception
        fresh_id = at_corrupt.query_params.get("session")
        assert isinstance(fresh_id, str) and fresh_id
        assert fresh_id != "corrupted-id"
        assert at_corrupt.session_state["wizard_state"].step_number == 1
        assert at_corrupt.session_state["wizard_state"].last_result is None


def test_streamlit_start_over_clears_state_and_mints_new_session_id_in_url(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("optihome.ui.map.st_folium", lambda *_args, **_kwargs: {})
    session_db = tmp_path / "reset_sessions.sqlite"
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )

    with _make_runtime(
        tmp_path,
        session_db_path=session_db,
        updates=[
            ConstraintUpdate(
                commute_constraints=(work,),
                budget_max_deposit=50_000,
                deals=(Deal.JEONSE,),
                housing_types=(HousingType.APARTMENT,),
                min_floor_space=59.0,
            )
        ],
    ) as runtime:
        at = AppTest.from_file(str(APP_PATH))
        at.session_state["runtime"] = runtime
        at.run(timeout=15)
        original_sid = at.query_params.get("session")
        assert isinstance(original_sid, str) and original_sid

        at.text_area[0].input("강남 테헤란로 30분 전세 아파트 5억 59m²")
        at.button[0].click().run(timeout=15)
        assert not at.exception
        assert at.session_state["wizard_state"].last_result is not None

        next(b for b in at.button if b.label == "처음부터 다시").click().run(timeout=15)
        assert not at.exception

        new_sid = at.query_params.get("session")
        assert isinstance(new_sid, str) and new_sid
        assert new_sid != original_sid
        reset_state = at.session_state["wizard_state"]
        assert reset_state.step_number == 1
        assert reset_state.last_result is None
        assert reset_state.selected_candidate_key is None

        # Refreshing on the new session URL preserves the clean state with no stale carry-over
        at_reloaded = AppTest.from_file(str(APP_PATH))
        at_reloaded.session_state["runtime"] = runtime
        at_reloaded.query_params["session"] = new_sid
        at_reloaded.run(timeout=15)

        assert not at_reloaded.exception
        assert at_reloaded.query_params.get("session") == new_sid
        assert at_reloaded.session_state["wizard_state"] == reset_state
