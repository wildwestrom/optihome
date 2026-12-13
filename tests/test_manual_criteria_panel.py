"""Unit and Streamlit AppTest integration tests for the editable manual criteria panel."""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest
from test_streamlit_shell import (
    APP_PATH,
    _LocalGeocoder,
    _LocalHousingRepo,
    _LocalIsochroneProvider,
    _make_test_runtime,
    _StubClassifier,
    _StubLLM,
)

from optihome.app.runtime import OptiHomeRuntime
from optihome.app.search import DestinationNotFoundError
from optihome.domain import (
    Budget,
    CommuteConstraint,
    ConstraintUpdate,
    Deal,
    HousingType,
    Priority,
    QuestionTopic,
    SearchCriteria,
    SearchOutcome,
    SortCriterion,
    TransportMode,
)


def test_apply_manual_criteria_updates_state_and_runs_search(tmp_path: Path) -> None:
    work = CommuteConstraint(
        label="직장",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        transport_mode=TransportMode.PUBLIC_TRANSPORT,
        priority=Priority.REQUIRED,
    )
    manual = SearchCriteria(
        commute_constraints=(work,),
        budget=Budget(max_deposit=50_000),
        deals=(Deal.JEONSE,),
        housing_types=(HousingType.APARTMENT,),
        min_floor_space=59.0,
        sort_criterion=SortCriterion.lowest_price(),
    )
    with _make_test_runtime(tmp_path, candidate_count=8, updates=[]) as runtime:
        state = runtime.initial_state()
        next_state = runtime.apply_manual_criteria(state, manual)

        assert next_state.criteria == manual
        assert next_state.last_result is not None
        assert len(next_state.last_result.candidates) == 8
        assert next_state.resolved_outcome is SearchOutcome.TARGET_REACHED
        assert QuestionTopic.COMMUTE in next_state.answered_topics
        assert QuestionTopic.BUDGET in next_state.answered_topics
        assert QuestionTopic.DEAL in next_state.answered_topics
        assert QuestionTopic.HOUSING_TYPE in next_state.answered_topics
        assert QuestionTopic.FLOOR_SPACE in next_state.answered_topics
        assert next_state.error_message is None


def test_apply_manual_criteria_preserves_non_commute_edits_on_destination_not_found(
    tmp_path: Path,
) -> None:
    class _FailingGeocoder(_LocalGeocoder):
        def geocode(self, query: str):  # type: ignore[no-untyped-def]
            if "없는주소" in query:
                return None
            return super().geocode(query)

    with OptiHomeRuntime(
        cache_path=tmp_path / "manual_err_cache.sqlite",
        geocoder=_FailingGeocoder(),
        isochrone_provider=_LocalIsochroneProvider(),
        housing_repo=_LocalHousingRepo(()),
        llm=_StubLLM([]),
        classifier=_StubClassifier(),
    ) as runtime:
        state = runtime.initial_state()
        bad_commute = CommuteConstraint(
            label="미확인",
            destination_query="세상에없는주소 9999",
            max_travel_minutes=30,
            priority=Priority.REQUIRED,
        )
        edited = SearchCriteria(
            commute_constraints=(bad_commute,),
            budget=Budget(max_sale=90_000),
            deals=(Deal.SALE,),
            housing_types=(HousingType.OFFICETEL,),
            min_floor_space=40.0,
        )
        next_state = runtime.apply_manual_criteria(state, edited)

        assert next_state.error_message is not None
        assert next_state.error_diagnostics is not None
        assert next_state.error_diagnostics.error_type == DestinationNotFoundError.__name__
        # Failed commute is rolled back, while non-commute edits are preserved
        assert next_state.criteria.commute_constraints == ()
        assert next_state.criteria.deals == (Deal.SALE,)
        assert next_state.criteria.budget == Budget(max_sale=90_000)
        assert next_state.criteria.housing_types == (HousingType.OFFICETEL,)
        assert next_state.criteria.min_floor_space == 40.0


def test_apply_manual_criteria_clearing_required_commute_resets_result(tmp_path: Path) -> None:
    work = CommuteConstraint(
        label="직장",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    with _make_test_runtime(tmp_path, candidate_count=8, updates=[]) as runtime:
        state = runtime.initial_state()
        searched = runtime.apply_manual_criteria(
            state,
            SearchCriteria(commute_constraints=(work,), budget=Budget()),
        )
        assert searched.last_result is not None

        cleared = runtime.apply_manual_criteria(
            searched,
            SearchCriteria(commute_constraints=(), budget=Budget()),
        )
        assert cleared.last_result is None
        assert cleared.resolved_outcome is None
        assert cleared.current_topic is QuestionTopic.COMMUTE
        assert QuestionTopic.COMMUTE not in cleared.answered_topics


def test_apptest_manual_criteria_bidirectional_sync_and_persistence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("optihome.ui.map.st_folium", lambda *_args, **_kwargs: {})
    with _make_test_runtime(
        tmp_path,
        candidate_count=8,
        updates=[
            # Chat turn after manual edit: only updates min_floor_space to 84m²
            ConstraintUpdate(min_floor_space=84.0),
        ],
    ) as runtime:
        at = AppTest.from_file(str(APP_PATH))
        at.session_state["runtime"] = runtime
        at.run(timeout=15)
        assert not at.exception

        # 1. Add a commute constraint in the manual editor
        at.button(key="manual_commute_add").click().run(timeout=15)
        assert not at.exception

        at.text_input(key="manual_commute_query_0").input("서울특별시 강남구 테헤란로 152")
        at.text_input(key="manual_commute_label_0").input("회사")
        at.selectbox(key="manual_commute_mode_0").select(TransportMode.DRIVING)
        at.number_input(key="manual_commute_minutes_0").set_value(25)
        at.selectbox(key="manual_commute_priority_0").select(Priority.REQUIRED)
        at.multiselect(key="manual_criteria_housing_types").select(HousingType.APARTMENT)
        at.selectbox(key="manual_criteria_deal_type").select(Deal.JEONSE).run(timeout=15)
        assert not at.exception

        at.number_input(key="manual_criteria_max_deposit").set_value(60_000)
        at.number_input(key="manual_criteria_min_floor_space").set_value(59.0)
        at.selectbox(key="manual_criteria_sort_criterion").select(SortCriterion.lowest_price())

        # 2. Apply manual criteria -> triggers search, updates state & persists to SQLite
        at.button(key="manual_criteria_apply").click().run(timeout=15)
        assert not at.exception

        state = at.session_state["wizard_state"]
        assert len(state.criteria.commute_constraints) == 1
        assert state.criteria.commute_constraints[0].label == "회사"
        assert state.criteria.commute_constraints[0].transport_mode is TransportMode.DRIVING
        assert state.criteria.commute_constraints[0].max_travel_minutes == 25
        assert state.criteria.housing_types == (HousingType.APARTMENT,)
        assert state.criteria.deals == (Deal.JEONSE,)
        assert state.criteria.budget.max_deposit == 60_000
        assert state.criteria.min_floor_space == 59.0
        assert state.criteria.sort_criterion == SortCriterion.lowest_price()
        assert state.last_result is not None
        assert len(state.last_result.candidates) == 8

        # Ranked results sort selector is synced with manual panel sort criterion
        assert (
            at.selectbox(key="ranked_results_sort_criterion").value
            == SortCriterion.lowest_price()
        )

        # Persisted to SQLite session store
        session_id = at.session_state["session_id"]
        loaded = runtime.load_session(session_id)
        assert loaded is not None
        assert loaded.criteria == state.criteria

        # 3. Subsequent chat turn sees & preserves manual edits, and reflects back into manual panel
        at.text_area[0].input("전용면적은 84m² 이상으로 해주세요")
        at.button[0].click().run(timeout=15)
        assert not at.exception

        after_chat = at.session_state["wizard_state"]
        assert after_chat.criteria.min_floor_space == 84.0
        assert after_chat.criteria.budget.max_deposit == 60_000
        assert after_chat.criteria.commute_constraints[0].label == "회사"
        assert at.number_input(key="manual_criteria_min_floor_space").value == 84.0
