"""Tests for user-driven Candidate inspection projection (optihome.domain.inspection)."""

from __future__ import annotations

import pytest
from streamlit.testing.v1 import AppTest

from optihome.domain import (
    Budget,
    Candidate,
    CommuteConstraint,
    Deal,
    HousingType,
    LiveListing,
    LiveListingsState,
    LiveListingsStatus,
    NeighborhoodAssessment,
    NeighborhoodAssessmentState,
    NeighborhoodAssessmentStatus,
    Precision,
    Priority,
    QuestionTopic,
    SearchCriteria,
    build_candidate_inspection,
    candidate_key,
    find_candidate_by_key,
    precision_caveat,
)


def _sample_candidate(
    *,
    location_id: int = 101,
    housing_type: HousingType = HousingType.APARTMENT,
    deal: Deal = Deal.JEONSE,
    precision: Precision = Precision.JIBUN,
    transaction_count: int = 7,
    latest_amount_manwon: int = 42_000,
    latest_monthly_rent_manwon: int = 0,
    latest_floor_space: float | None = 59.8,
    matched_preferred: tuple[str, ...] = (),
) -> Candidate:
    return Candidate(
        location_id=location_id,
        housing_type=housing_type,
        deal=deal,
        precision=precision,
        transaction_count=transaction_count,
        lat=37.501,
        lon=127.036,
        address="서울특별시 강남구 역삼동 123",
        building_name="역삼테스트아파트",
        latest_amount_manwon=latest_amount_manwon,
        latest_monthly_rent_manwon=latest_monthly_rent_manwon,
        latest_floor_space=latest_floor_space,
        latest_contract_date="2026-10-15",
        matched_preferred=matched_preferred,
    )


def test_inspection_shows_only_commute_fit_when_only_commute_was_asked() -> None:
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    criteria = SearchCriteria(commute_constraints=(work,), budget=Budget())
    cand = _sample_candidate(precision=Precision.JIBUN, transaction_count=12)

    inspection = build_candidate_inspection(
        cand,
        criteria=criteria,
        answered_topics=frozenset({QuestionTopic.COMMUTE}),
    )

    assert inspection.title == "역삼테스트아파트"
    assert inspection.address == "서울특별시 강남구 역삼동 123"
    assert inspection.attributes == ()
    assert len(inspection.commute_fits) == 1
    assert inspection.commute_fits[0].label == "Work"
    assert inspection.commute_fits[0].max_travel_minutes == 30
    assert inspection.commute_fits[0].priority is Priority.REQUIRED
    assert inspection.commute_fits[0].satisfied is True
    assert inspection.precision_caveat is None


def test_inspection_includes_only_answered_or_active_attributes_with_constraint_notes() -> None:
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    criteria = SearchCriteria(
        commute_constraints=(work,),
        budget=Budget(max_deposit=50_000),
        min_floor_space=55.0,
    )
    cand = _sample_candidate(
        deal=Deal.JEONSE,
        latest_amount_manwon=42_000,
        latest_floor_space=59.8,
    )

    inspection = build_candidate_inspection(
        cand,
        criteria=criteria,
        answered_topics=frozenset({QuestionTopic.COMMUTE, QuestionTopic.BUDGET}),
    )

    by_key = {attr.key: attr for attr in inspection.attributes}
    assert set(by_key.keys()) == {"price", "floor_space"}
    assert by_key["price"].value == "42,000만원"
    assert by_key["price"].constraint_note == "예산 이내 (≤ 50,000만원)"
    assert by_key["floor_space"].value == "59.8 m²"
    assert by_key["floor_space"].constraint_note == "충족 (≥ 55.0 m²)"


def test_inspection_formats_wolse_price_and_distinguishes_required_and_preferred_commutes() -> None:
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    gym = CommuteConstraint(
        label="Gym",
        destination_query="서울특별시 송파구 올림픽로 300",
        max_travel_minutes=15,
        priority=Priority.PREFERRED,
    )
    parents = CommuteConstraint(
        label="Parents",
        destination_query="서울특별시 마포구 양화로 160",
        max_travel_minutes=20,
        priority=Priority.PREFERRED,
    )
    criteria = SearchCriteria(
        commute_constraints=(work, gym, parents),
        budget=Budget(max_deposit=2_000, max_monthly_rent=100),
        deals=(Deal.WOLSE,),
        housing_types=(HousingType.OFFICETEL,),
    )
    cand = _sample_candidate(
        housing_type=HousingType.OFFICETEL,
        deal=Deal.WOLSE,
        latest_amount_manwon=1_500,
        latest_monthly_rent_manwon=85,
        matched_preferred=("Gym",),
    )

    inspection = build_candidate_inspection(
        cand,
        criteria=criteria,
        answered_topics=frozenset(
            {
                QuestionTopic.COMMUTE,
                QuestionTopic.EXTRA_COMMUTE,
                QuestionTopic.BUDGET,
                QuestionTopic.DEAL,
                QuestionTopic.HOUSING_TYPE,
            }
        ),
    )

    by_key = {attr.key: attr for attr in inspection.attributes}
    assert set(by_key.keys()) == {"price", "deal", "housing_type"}
    assert by_key["price"].value == "1,500만원 / 월 85만원"
    assert by_key["price"].constraint_note == "보증금 이내 (≤ 2,000만원), 월세 이내 (≤ 100만원)"
    assert "월세" in by_key["deal"].value
    assert "오피스텔" in by_key["housing_type"].value

    fits = {fit.label: fit for fit in inspection.commute_fits}
    assert fits["Work"].satisfied is True
    assert fits["Gym"].satisfied is True
    assert fits["Parents"].satisfied is False


def test_inspection_housing_type_labels_cover_supported_types_without_detached() -> None:
    criteria = SearchCriteria(commute_constraints=(), budget=Budget())
    expected = {
        HousingType.APARTMENT: "아파트",
        HousingType.VILLA: "연립·다세대",
        HousingType.OFFICETEL: "오피스텔",
    }
    assert set(expected.keys()) == set(HousingType)
    for ht, label in expected.items():
        inspection = build_candidate_inspection(
            _sample_candidate(housing_type=ht),
            criteria=criteria,
            answered_topics=frozenset({QuestionTopic.HOUSING_TYPE}),
        )
        by_key = {attr.key: attr for attr in inspection.attributes}
        assert by_key["housing_type"].value == label
        assert "단독" not in by_key["housing_type"].value
        assert "다가구" not in by_key["housing_type"].value


def test_precision_caveat_flags_approximate_precisions_and_stays_silent_for_exact() -> None:
    assert precision_caveat(Precision.JIBUN) is None
    assert precision_caveat(Precision.ROAD_ADDR) is None

    dong_note = precision_caveat(Precision.DONG)
    road_note = precision_caveat(Precision.ROAD)
    road_dong_note = precision_caveat(Precision.ROAD_DONG)

    assert dong_note is not None and "동 단위" in dong_note
    assert road_note is not None and "도로명 단위" in road_note
    assert road_dong_note is not None and "동·도로명 단위" in road_dong_note

    criteria = SearchCriteria(commute_constraints=(), budget=Budget())
    dong_cand = _sample_candidate(precision=Precision.DONG)
    inspection = build_candidate_inspection(
        dong_cand,
        criteria=criteria,
        answered_topics=frozenset(),
    )
    assert inspection.precision_caveat == dong_note


def test_inspection_reports_above_budget_and_below_floor_space_when_relaxed_candidate_exceeds_limits() -> (
    None
):
    criteria = SearchCriteria(
        commute_constraints=(),
        budget=Budget(max_deposit=30_000),
        min_floor_space=60.0,
    )
    relaxed_cand = _sample_candidate(
        deal=Deal.JEONSE,
        latest_amount_manwon=35_000,
        latest_floor_space=52.0,
    )

    inspection = build_candidate_inspection(
        relaxed_cand,
        criteria=criteria,
        answered_topics=frozenset({QuestionTopic.BUDGET, QuestionTopic.FLOOR_SPACE}),
    )

    by_key = {attr.key: attr for attr in inspection.attributes}
    assert by_key["price"].constraint_note == "예산 초과 (≤ 30,000만원)"
    assert by_key["floor_space"].constraint_note == "미달 (≥ 60.0 m²)"


def test_find_candidate_by_key_matches_compound_key_or_returns_none() -> None:
    apt_jeonse = _sample_candidate(
        location_id=101,
        housing_type=HousingType.APARTMENT,
        deal=Deal.JEONSE,
    )
    apt_sale = _sample_candidate(
        location_id=101,
        housing_type=HousingType.APARTMENT,
        deal=Deal.SALE,
    )
    candidates = [apt_jeonse, apt_sale]

    assert find_candidate_by_key(candidates, None) is None
    assert find_candidate_by_key(candidates, candidate_key(apt_sale)) is apt_sale
    assert (
        find_candidate_by_key(candidates, (101, HousingType.OFFICETEL, Deal.JEONSE)) is None
    )


def test_neighborhood_assessment_state_defaults_and_validates_ready_invariant() -> None:
    idle = NeighborhoodAssessmentState()
    assert idle.status is NeighborhoodAssessmentStatus.IDLE
    assert idle.assessment is None
    assert idle.error is None

    assessment = NeighborhoodAssessment(summary="Quiet residential pocket.")
    ready = NeighborhoodAssessmentState(
        status=NeighborhoodAssessmentStatus.READY,
        assessment=assessment,
    )
    assert ready.assessment == assessment

    with pytest.raises(ValueError, match="assessment"):
        NeighborhoodAssessmentState(status=NeighborhoodAssessmentStatus.READY, assessment=None)


def _render_inspection_card_app(
    live_listings: LiveListingsState | None = None,
) -> AppTest:
    def _app() -> None:
        import streamlit as st

        from optihome.domain import (
            Budget,
            Candidate,
            Deal,
            HousingType,
            Precision,
            SearchCriteria,
            build_candidate_inspection,
        )
        from optihome.ui.inspection import render_candidate_inspection_card

        cand = Candidate(
            location_id=101,
            housing_type=HousingType.APARTMENT,
            deal=Deal.JEONSE,
            precision=Precision.JIBUN,
            transaction_count=7,
            lat=37.501,
            lon=127.036,
            address="서울특별시 강남구 역삼동 123",
            building_name="역삼테스트아파트",
            latest_amount_manwon=42_000,
            latest_monthly_rent_manwon=0,
            latest_floor_space=59.8,
            latest_contract_date="2026-10-15",
        )
        inspection = build_candidate_inspection(
            cand,
            criteria=SearchCriteria(commute_constraints=(), budget=Budget()),
            answered_topics=frozenset(),
        )
        st.session_state["action"] = render_candidate_inspection_card(
            inspection,
            live_listings=st.session_state["live_listings"],
        )

    at = AppTest.from_function(_app)
    at.session_state["live_listings"] = live_listings
    at.run(timeout=15)
    return at


def test_inspection_card_live_listings_idle_emits_fetch_action() -> None:
    at = _render_inspection_card_app(LiveListingsState())
    assert not at.exception

    action = at.session_state["action"]
    assert action.fetch_live_listings_clicked is False
    assert action.refresh_live_listings_clicked is False

    check_btn = next(b for b in at.button if b.label == "실시간 매물 확인")
    check_btn.click().run(timeout=15)
    assert not at.exception

    clicked_action = at.session_state["action"]
    assert clicked_action.fetch_live_listings_clicked is True
    assert clicked_action.refresh_live_listings_clicked is False


def test_inspection_card_live_listings_ready_renders_matches_timestamp_and_refresh() -> None:
    jeonse_listing = LiveListing(
        article_id="art-1",
        housing_type=HousingType.APARTMENT,
        deal=Deal.JEONSE,
        amount_manwon=42_000,
        floor_space_m2=59.8,
        floor_info="12/20층",
        listing_url="https://new.land.naver.com/complexes/100?a=APT&articleNo=art-1",
    )
    wolse_listing = LiveListing(
        article_id="art-2",
        housing_type=HousingType.APARTMENT,
        deal=Deal.WOLSE,
        amount_manwon=2_000,
        monthly_rent_manwon=95,
        floor_space_m2=84.2,
        floor_info="5/20층",
        listing_url="https://new.land.naver.com/complexes/100?a=APT&articleNo=art-2",
    )
    state = LiveListingsState(
        status=LiveListingsStatus.READY,
        listings=(jeonse_listing, wolse_listing),
        total_cached_count=4,
        fetched_at="2026-12-12T03:10:00+00:00",
        cache_hit=True,
    )

    at = _render_inspection_card_app(state)
    assert not at.exception

    markdown_text = "\n".join(md.value for md in at.markdown)
    assert "**전세**" in markdown_text
    assert "42,000만원" in markdown_text
    assert "59.8 m²" in markdown_text
    assert "12/20층" in markdown_text
    assert "https://new.land.naver.com/complexes/100?a=APT&articleNo=art-1" in markdown_text
    assert "**월세**" in markdown_text
    assert "2,000만원 / 월 95만원" in markdown_text
    assert "84.2 m²" in markdown_text
    assert "5/20층" in markdown_text
    assert "https://new.land.naver.com/complexes/100?a=APT&articleNo=art-2" in markdown_text
    assert any("2026-12-12T03:10:00+00:00" in c.value for c in at.caption)

    refresh_btn = next(b for b in at.button if b.label == "매물 새로고침")
    refresh_btn.click().run(timeout=15)
    assert not at.exception
    assert at.session_state["action"].refresh_live_listings_clicked is True
    assert at.session_state["action"].fetch_live_listings_clicked is False


def test_inspection_card_live_listings_ready_zero_matches_shows_cached_count_notice() -> None:
    state = LiveListingsState(
        status=LiveListingsStatus.READY,
        listings=(),
        total_cached_count=3,
        fetched_at="2026-12-12T03:11:00+00:00",
        cache_hit=True,
    )

    at = _render_inspection_card_app(state)
    assert not at.exception
    assert any("3" in info.value and "조건" in info.value for info in at.info)
    assert any("2026-12-12T03:11:00+00:00" in c.value for c in at.caption)
    assert any(b.label == "매물 새로고침" for b in at.button)


def test_inspection_card_live_listings_unavailable_shows_notice_and_refresh() -> None:
    state = LiveListingsState(
        status=LiveListingsStatus.UNAVAILABLE,
        fetched_at="2026-12-12T03:12:00+00:00",
        cache_hit=False,
    )

    at = _render_inspection_card_app(state)
    assert not at.exception
    assert any("네이버 부동산" in info.value for info in at.info)
    assert any("2026-12-12T03:12:00+00:00" in c.value for c in at.caption)

    refresh_btn = next(b for b in at.button if b.label == "매물 새로고침")
    refresh_btn.click().run(timeout=15)
    assert not at.exception
    assert at.session_state["action"].refresh_live_listings_clicked is True
    assert at.session_state["action"].fetch_live_listings_clicked is False


def test_inspection_card_live_listings_failed_shows_warning_and_retry() -> None:
    state = LiveListingsState(
        status=LiveListingsStatus.FAILED,
        error="Playwright timed out waiting for listings response",
    )

    at = _render_inspection_card_app(state)
    assert not at.exception
    assert any(
        "Playwright timed out waiting for listings response" in w.value for w in at.warning
    )

    retry_btn = next(b for b in at.button if b.label == "실시간 매물 다시 시도")
    retry_btn.click().run(timeout=15)
    assert not at.exception
    assert at.session_state["action"].refresh_live_listings_clicked is True
    assert at.session_state["action"].fetch_live_listings_clicked is False
