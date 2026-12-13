"""Tests for the core domain model matching the Lean spec in spec/."""

from __future__ import annotations

import math
from typing import Any, cast

import pytest

from optihome.domain import (
    MAX_CANDIDATES,
    MIN_CANDIDATES,
    Budget,
    Candidate,
    CommuteConstraint,
    ConstraintUpdate,
    Deal,
    HousingType,
    Precision,
    Priority,
    QuestionTopic,
    SearchCriteria,
    SearchOutcome,
    Transaction,
    TransportMode,
    classify_outcome,
    merge_criteria,
    resolve_outcome,
    topics_populated_by,
)


def _tx(
    *,
    location_id: int = 1,
    housing_type: HousingType = HousingType.APARTMENT,
    deal: Deal = Deal.JEONSE,
    amount_manwon: int = 30_000,
    monthly_rent_manwon: int = 0,
    floor_space: float | None = 59.5,
    precision: Precision = Precision.JIBUN,
    contract_date: str = "2026-10-15",
) -> Transaction:
    return Transaction(
        housing_type=housing_type,
        deal=deal,
        amount_manwon=amount_manwon,
        monthly_rent_manwon=monthly_rent_manwon,
        floor_space=floor_space,
        location_id=location_id,
        precision=precision,
        lat=37.5,
        lon=127.0,
        sigungu="서울특별시 강남구 역삼동",
        jibun="737",
        road="테헤란로 152",
        building_name="테스트아파트",
        contract_date=contract_date,
    )


def test_housing_type_matches_lean_spec_without_detached() -> None:
    assert tuple(HousingType) == (
        HousingType.APARTMENT,
        HousingType.VILLA,
        HousingType.OFFICETEL,
    )
    assert not hasattr(HousingType, "DETACHED")
    with pytest.raises(ValueError):
        HousingType("detached")


def test_candidate_from_transactions_excludes_detached_records() -> None:
    detached_tx = _tx(
        location_id=99,
        housing_type=cast(Any, "detached"),
        deal=Deal.SALE,
        amount_manwon=20_000,
    )
    apt_tx = _tx(
        location_id=1,
        housing_type=HousingType.APARTMENT,
        deal=Deal.JEONSE,
        amount_manwon=30_000,
    )

    result = Candidate.from_transactions_with_diagnostics(
        None,
        None,
        Budget(),
        None,
        [detached_tx, apt_tx],
    )
    assert len(result.candidates) == 1
    assert result.candidates[0].location_id == 1
    assert result.candidates[0].housing_type is HousingType.APARTMENT
    assert result.funnel.geocoded_count == 1
    assert result.funnel.surviving_transaction_count == 1
    assert result.funnel.candidate_count == 1


def test_budget_matches_sale_jeonse_wolse_and_none_caps() -> None:
    unbounded = Budget()
    assert unbounded.matches(_tx(deal=Deal.SALE, amount_manwon=999_999))
    assert unbounded.matches(_tx(deal=Deal.JEONSE, amount_manwon=999_999))
    assert unbounded.matches(_tx(deal=Deal.WOLSE, amount_manwon=50_000, monthly_rent_manwon=500))

    capped = Budget(max_sale=80_000, max_deposit=40_000, max_monthly_rent=100)
    assert capped.matches(_tx(deal=Deal.SALE, amount_manwon=80_000))
    assert not capped.matches(_tx(deal=Deal.SALE, amount_manwon=80_001))

    assert capped.matches(_tx(deal=Deal.JEONSE, amount_manwon=40_000))
    assert not capped.matches(_tx(deal=Deal.JEONSE, amount_manwon=40_001))

    assert capped.matches(_tx(deal=Deal.WOLSE, amount_manwon=40_000, monthly_rent_manwon=100))
    assert not capped.matches(_tx(deal=Deal.WOLSE, amount_manwon=40_001, monthly_rent_manwon=100))
    assert not capped.matches(_tx(deal=Deal.WOLSE, amount_manwon=40_000, monthly_rent_manwon=101))

    rent_only_cap = Budget(max_monthly_rent=80)
    assert rent_only_cap.matches(_tx(deal=Deal.WOLSE, amount_manwon=999_999, monthly_rent_manwon=80))
    assert not rent_only_cap.matches(
        _tx(deal=Deal.WOLSE, amount_manwon=1_000, monthly_rent_manwon=81)
    )


def test_candidate_from_transactions_distinguishes_none_vs_empty_filters() -> None:
    txs = [
        _tx(location_id=1, housing_type=HousingType.APARTMENT, deal=Deal.JEONSE),
        _tx(location_id=2, housing_type=HousingType.VILLA, deal=Deal.WOLSE, monthly_rent_manwon=50),
    ]

    # None allows all
    all_cands = Candidate.from_transactions(None, None, Budget(), None, txs)
    assert len(all_cands) == 2

    # Empty list matches none (Candidate.fromTransactions_emptyHousingTypes_isEmpty / emptyDeals)
    assert Candidate.from_transactions([], None, Budget(), None, txs) == []
    assert Candidate.from_transactions(None, [], Budget(), None, txs) == []

    # Specific subsets filter properly
    apt_only = Candidate.from_transactions([HousingType.APARTMENT], None, Budget(), None, txs)
    assert [c.location_id for c in apt_only] == [1]

    wolse_only = Candidate.from_transactions(None, [Deal.WOLSE], Budget(), None, txs)
    assert [c.location_id for c in wolse_only] == [2]


def test_candidate_from_transactions_strictly_excludes_missing_floor_space_when_min_set() -> None:
    txs = [
        _tx(location_id=1, floor_space=None),
        _tx(location_id=2, floor_space=math.nan),
        _tx(location_id=3, floor_space=49.9),
        _tx(location_id=4, floor_space=50.0),
        _tx(location_id=5, floor_space=84.0),
    ]

    # When min_floor_space is None, missing floor space is allowed
    all_cands = Candidate.from_transactions(None, None, Budget(), None, txs)
    assert {c.location_id for c in all_cands} == {1, 2, 3, 4, 5}

    # When min_floor_space is set, None and NaN are strictly excluded
    filtered = Candidate.from_transactions(None, None, Budget(), 50.0, txs)
    assert {c.location_id for c in filtered} == {4, 5}


def test_candidate_from_transactions_deduplicates_by_location_housing_deal_and_counts() -> None:
    txs = [
        # Same (location_id=1, apartment, jeonse) -> 2 affordable, 1 over-budget
        _tx(location_id=1, housing_type=HousingType.APARTMENT, deal=Deal.JEONSE, amount_manwon=25_000, contract_date="2026-10-20"),
        _tx(location_id=1, housing_type=HousingType.APARTMENT, deal=Deal.JEONSE, amount_manwon=28_000, contract_date="2026-09-10"),
        _tx(location_id=1, housing_type=HousingType.APARTMENT, deal=Deal.JEONSE, amount_manwon=99_000, contract_date="2026-10-25"),
        # Same location_id=1, different deal -> separate candidate
        _tx(location_id=1, housing_type=HousingType.APARTMENT, deal=Deal.SALE, amount_manwon=50_000),
        # Same location_id=1, different housing_type -> separate candidate
        _tx(location_id=1, housing_type=HousingType.OFFICETEL, deal=Deal.JEONSE, amount_manwon=20_000),
    ]

    cands = Candidate.from_transactions(
        None,
        None,
        Budget(max_sale=60_000, max_deposit=30_000),
        None,
        txs,
    )

    assert len(cands) == 3
    keys = [(c.location_id, c.housing_type, c.deal) for c in cands]
    assert len(keys) == len(set(keys))

    by_key = {(c.location_id, c.housing_type, c.deal): c for c in cands}
    apt_jeonse = by_key[(1, HousingType.APARTMENT, Deal.JEONSE)]
    assert apt_jeonse.transaction_count == 2
    assert apt_jeonse.latest_amount_manwon == 25_000
    assert all(c.transaction_count >= 1 for c in cands)


def test_candidate_from_transactions_preserves_all_geocoded_precisions() -> None:
    precisions = [
        Precision.JIBUN,
        Precision.ROAD_ADDR,
        Precision.ROAD_DONG,
        Precision.ROAD,
        Precision.DONG,
    ]
    txs = [_tx(location_id=i + 1, precision=p) for i, p in enumerate(precisions)]

    cands = Candidate.from_transactions(None, None, Budget(), None, txs)

    assert [c.precision for c in cands] == precisions


def test_classify_outcome() -> None:
    assert MIN_CANDIDATES == 3
    assert MAX_CANDIDATES == 10

    assert classify_outcome(0) is SearchOutcome.TOO_FEW
    assert classify_outcome(2) is SearchOutcome.TOO_FEW
    assert classify_outcome(3) is SearchOutcome.TARGET_REACHED
    assert classify_outcome(10) is SearchOutcome.TARGET_REACHED
    assert classify_outcome(11) is SearchOutcome.TOO_MANY


def test_resolve_outcome_matches_lean_spec() -> None:
    # resolveOutcome_tooMany_exhausted_is_targetReached
    assert resolve_outcome(SearchOutcome.TOO_MANY, False) is SearchOutcome.TARGET_REACHED

    # resolveOutcome_withUnansweredTopics_unchanged
    for outcome in SearchOutcome:
        assert resolve_outcome(outcome, True) is outcome

    # resolveOutcome_neverTooMany_whenExhausted
    assert resolve_outcome(SearchOutcome.TOO_FEW, False) is SearchOutcome.TOO_FEW
    assert resolve_outcome(SearchOutcome.TARGET_REACHED, False) is SearchOutcome.TARGET_REACHED


def test_merge_criteria_and_topics_populated_in_single_update() -> None:
    base = SearchCriteria(commute_constraints=(), budget=Budget())
    work = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
        transport_mode=TransportMode.PUBLIC_TRANSPORT,
    )
    update = ConstraintUpdate(
        commute_constraints=(work,),
        budget_max_deposit=50_000,
        deals=(Deal.JEONSE,),
        housing_types=(HousingType.APARTMENT,),
        min_floor_space=59.0,
    )

    merged = merge_criteria(base, update)
    assert merged.commute_constraints == (work,)
    assert merged.budget == Budget(max_sale=None, max_deposit=50_000, max_monthly_rent=None)
    assert merged.deals == (Deal.JEONSE,)
    assert merged.housing_types == (HousingType.APARTMENT,)
    assert merged.min_floor_space == 59.0

    populated = topics_populated_by(update, merged)
    assert populated == frozenset(
        {
            QuestionTopic.COMMUTE,
            QuestionTopic.BUDGET,
            QuestionTopic.DEAL,
            QuestionTopic.HOUSING_TYPE,
            QuestionTopic.FLOOR_SPACE,
        }
    )


def test_merge_criteria_updates_existing_commute_and_supports_clearing() -> None:
    work_30 = CommuteConstraint(
        label="Work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    current = SearchCriteria(
        commute_constraints=(work_30,),
        budget=Budget(max_deposit=30_000, max_monthly_rent=100),
        housing_types=(HousingType.APARTMENT,),
        deals=(Deal.WOLSE,),
        min_floor_space=50.0,
    )
    work_45 = CommuteConstraint(
        label="work",
        destination_query="서울특별시 강남구 테헤란로 152",
        max_travel_minutes=45,
        priority=Priority.REQUIRED,
    )
    gym = CommuteConstraint(
        label="Gym",
        destination_query="서울특별시 송파구 올림픽로 300",
        max_travel_minutes=20,
        priority=Priority.PREFERRED,
    )
    update = ConstraintUpdate(
        commute_constraints=(work_45, gym),
        budget_max_deposit=40_000,
        clear_housing_types=True,
        clear_min_floor_space=True,
    )

    merged = merge_criteria(current, update)
    assert len(merged.commute_constraints) == 2
    assert merged.commute_constraints[0].max_travel_minutes == 45
    assert merged.commute_constraints[1] == gym
    assert merged.budget == Budget(max_sale=None, max_deposit=40_000, max_monthly_rent=100)
    assert merged.housing_types is None
    assert merged.deals == (Deal.WOLSE,)
    assert merged.min_floor_space is None
    assert QuestionTopic.EXTRA_COMMUTE in topics_populated_by(update, merged)
