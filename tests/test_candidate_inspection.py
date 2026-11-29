"""Tests for user-driven Candidate inspection projection (optihome.domain.inspection)."""

from __future__ import annotations

import pytest

from optihome.domain import (
    Budget,
    Candidate,
    CommuteConstraint,
    Deal,
    HousingType,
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
    assert by_key["price"].constraint_note == "within ≤ 50,000만원"
    assert by_key["floor_space"].value == "59.8 m²"
    assert by_key["floor_space"].constraint_note == "meets ≥ 55.0 m²"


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
    assert by_key["price"].constraint_note == "within deposit ≤ 2,000만원, within rent ≤ 100만원"
    assert "Wolse" in by_key["deal"].value
    assert "Officetel" in by_key["housing_type"].value

    fits = {fit.label: fit for fit in inspection.commute_fits}
    assert fits["Work"].satisfied is True
    assert fits["Gym"].satisfied is True
    assert fits["Parents"].satisfied is False


def test_precision_caveat_flags_approximate_precisions_and_stays_silent_for_exact() -> None:
    assert precision_caveat(Precision.JIBUN) is None
    assert precision_caveat(Precision.ROAD_ADDR) is None

    dong_note = precision_caveat(Precision.DONG)
    road_note = precision_caveat(Precision.ROAD)
    road_dong_note = precision_caveat(Precision.ROAD_DONG)

    assert dong_note is not None and "dong" in dong_note
    assert road_note is not None and "road" in road_note
    assert road_dong_note is not None and "road_dong" in road_dong_note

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
    assert by_key["price"].constraint_note == "above ≤ 30,000만원"
    assert by_key["floor_space"].constraint_note == "below ≥ 60.0 m²"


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
