"""Tests for pure constraint-relaxation domain rules matching Spec.Relaxation."""

from __future__ import annotations

from optihome.domain import (
    Budget,
    CommuteConstraint,
    Deal,
    HousingType,
    Priority,
    RelaxationAction,
    RelaxationMode,
    SearchCriteria,
    applicable_relaxation_actions,
    apply_relaxation_action,
    revert_relaxation_actions,
)


def _sample_criteria() -> SearchCriteria:
    return SearchCriteria(
        commute_constraints=(
            CommuteConstraint(
                label="Work",
                destination_query="서울특별시 강남구 테헤란로 152",
                max_travel_minutes=20,
                priority=Priority.REQUIRED,
            ),
            CommuteConstraint(
                label="Gym",
                destination_query="서울특별시 송파구 올림픽로 300",
                max_travel_minutes=15,
                priority=Priority.PREFERRED,
            ),
        ),
        budget=Budget(max_sale=60_000, max_deposit=30_000, max_monthly_rent=100),
        housing_types=(HousingType.APARTMENT,),
        deals=(Deal.JEONSE,),
        min_floor_space=60.0,
    )


def test_relaxation_enums_match_lean_spec_variants() -> None:
    assert {a.value for a in RelaxationAction} == {
        "expand_commute",
        "increase_budget",
        "broaden_housing_types",
        "broaden_deals",
        "lower_min_floor_space",
    }
    assert {m.value for m in RelaxationMode} == {"propose", "auto_apply"}


def test_applicable_relaxation_actions_filters_by_active_constraints_and_locks() -> None:
    full = _sample_criteria()
    assert set(applicable_relaxation_actions(full)) == set(RelaxationAction)

    locked = frozenset({RelaxationAction.INCREASE_BUDGET, RelaxationAction.BROADEN_DEALS})
    remaining = applicable_relaxation_actions(full, locked_actions=locked)
    assert RelaxationAction.INCREASE_BUDGET not in remaining
    assert RelaxationAction.BROADEN_DEALS not in remaining
    assert set(remaining) == {
        RelaxationAction.EXPAND_COMMUTE,
        RelaxationAction.BROADEN_HOUSING_TYPES,
        RelaxationAction.LOWER_MIN_FLOOR_SPACE,
    }

    # Empty required intersection can only be fixed by expanding required commutes
    assert applicable_relaxation_actions(full, empty_required_intersection=True) == (
        RelaxationAction.EXPAND_COMMUTE,
    )
    assert (
        applicable_relaxation_actions(
            full,
            locked_actions=frozenset({RelaxationAction.EXPAND_COMMUTE}),
            empty_required_intersection=True,
        )
        == ()
    )

    # Criteria with no optional filters set -> only EXPAND_COMMUTE applies
    minimal = SearchCriteria(
        commute_constraints=(full.commute_constraints[0],),
        budget=Budget(),
    )
    assert applicable_relaxation_actions(minimal) == (RelaxationAction.EXPAND_COMMUTE,)


def test_apply_relaxation_action_loosens_each_dimension_independently() -> None:
    base = _sample_criteria()

    expanded, desc_commute = apply_relaxation_action(base, RelaxationAction.EXPAND_COMMUTE)
    assert expanded.commute_constraints[0].max_travel_minutes == 35
    assert expanded.commute_constraints[1].max_travel_minutes == 15  # preferred untouched
    assert expanded.budget == base.budget
    assert "Work" in desc_commute

    higher_budget, desc_budget = apply_relaxation_action(base, RelaxationAction.INCREASE_BUDGET)
    # base.deals == (Deal.JEONSE,) -> only max_deposit is active and bumped
    assert higher_budget.budget == Budget(
        max_sale=60_000,
        max_deposit=36_000,
        max_monthly_rent=100,
    )
    assert higher_budget.commute_constraints == base.commute_constraints
    assert "예산" in desc_budget

    all_deals_base = SearchCriteria(
        commute_constraints=base.commute_constraints,
        budget=base.budget,
        deals=None,
    )
    higher_all_budget, _ = apply_relaxation_action(all_deals_base, RelaxationAction.INCREASE_BUDGET)
    assert higher_all_budget.budget == Budget(
        max_sale=72_000,
        max_deposit=36_000,
        max_monthly_rent=120,
    )

    broader_housing, desc_housing = apply_relaxation_action(
        base, RelaxationAction.BROADEN_HOUSING_TYPES
    )
    assert broader_housing.housing_types is None
    assert broader_housing.deals == base.deals
    assert "주택 유형" in desc_housing

    broader_deals, desc_deals = apply_relaxation_action(base, RelaxationAction.BROADEN_DEALS)
    assert broader_deals.deals is None
    assert broader_deals.housing_types == base.housing_types
    assert "거래 유형" in desc_deals

    smaller_area, desc_area = apply_relaxation_action(base, RelaxationAction.LOWER_MIN_FLOOR_SPACE)
    assert smaller_area.min_floor_space == 48.0
    assert "전용면적" in desc_area

    tiny_base = SearchCriteria(
        commute_constraints=base.commute_constraints,
        budget=Budget(),
        min_floor_space=12.0,
    )
    cleared_area, _ = apply_relaxation_action(tiny_base, RelaxationAction.LOWER_MIN_FLOOR_SPACE)
    assert cleared_area.min_floor_space is None


def test_revert_relaxation_actions_restores_only_requested_dimensions() -> None:
    original = _sample_criteria()
    relaxed, _ = apply_relaxation_action(original, RelaxationAction.EXPAND_COMMUTE)
    relaxed, _ = apply_relaxation_action(relaxed, RelaxationAction.INCREASE_BUDGET)
    relaxed, _ = apply_relaxation_action(relaxed, RelaxationAction.BROADEN_HOUSING_TYPES)

    partial = revert_relaxation_actions(
        original=original,
        relaxed=relaxed,
        actions_to_revert=(RelaxationAction.INCREASE_BUDGET,),
    )
    assert partial.budget == original.budget
    assert partial.commute_constraints[0].max_travel_minutes == 35
    assert partial.housing_types is None

    fully_reverted = revert_relaxation_actions(
        original=original,
        relaxed=relaxed,
        actions_to_revert=(
            RelaxationAction.EXPAND_COMMUTE,
            RelaxationAction.INCREASE_BUDGET,
            RelaxationAction.BROADEN_HOUSING_TYPES,
        ),
    )
    assert fully_reverted == original


def test_broaden_housing_types_only_considers_apartment_villa_and_officetel() -> None:
    base = _sample_criteria()

    all_supported = SearchCriteria(
        commute_constraints=base.commute_constraints,
        budget=Budget(),
        housing_types=(
            HousingType.APARTMENT,
            HousingType.VILLA,
            HousingType.OFFICETEL,
        ),
    )
    assert RelaxationAction.BROADEN_HOUSING_TYPES not in applicable_relaxation_actions(all_supported)

    two_supported = SearchCriteria(
        commute_constraints=base.commute_constraints,
        budget=Budget(),
        housing_types=(HousingType.APARTMENT, HousingType.VILLA),
    )
    assert RelaxationAction.BROADEN_HOUSING_TYPES in applicable_relaxation_actions(two_supported)

    duplicated_single = SearchCriteria(
        commute_constraints=base.commute_constraints,
        budget=Budget(),
        housing_types=(HousingType.APARTMENT, HousingType.APARTMENT, HousingType.APARTMENT),
    )
    assert RelaxationAction.BROADEN_HOUSING_TYPES in applicable_relaxation_actions(duplicated_single)

    relaxed, desc = apply_relaxation_action(two_supported, RelaxationAction.BROADEN_HOUSING_TYPES)
    assert relaxed.housing_types is None
    assert "아파트" in desc
    assert "연립·다세대" in desc
    assert "오피스텔" in desc
    assert "단독" not in desc
    assert "다가구" not in desc


def test_broaden_deals_never_opens_uncapped_deal_types_when_budget_is_set() -> None:
    base = _sample_criteria()

    # User asked for wolse with deposit + monthly rent caps (no max_sale) ->
    # can safely broaden to (jeonse, wolse) because jeonse respects max_deposit,
    # but MUST NOT open uncapped sale!
    wolse_only = SearchCriteria(
        commute_constraints=base.commute_constraints,
        budget=Budget(max_deposit=15_000, max_monthly_rent=60),
        housing_types=(HousingType.OFFICETEL,),
        deals=(Deal.WOLSE,),
        min_floor_space=84.0,
    )
    assert RelaxationAction.BROADEN_DEALS in applicable_relaxation_actions(wolse_only)
    broader, desc = apply_relaxation_action(wolse_only, RelaxationAction.BROADEN_DEALS)
    assert broader.deals == (Deal.JEONSE, Deal.WOLSE)
    assert "전세" in desc
    assert "월세" in desc
    assert "매매" not in desc

    # Once already at (jeonse, wolse) with no max_sale, BROADEN_DEALS is no longer applicable
    assert RelaxationAction.BROADEN_DEALS not in applicable_relaxation_actions(broader)

    # Jeonse with deposit cap only -> neither sale nor wolse is fully capped -> cannot broaden
    jeonse_only = SearchCriteria(
        commute_constraints=base.commute_constraints,
        budget=Budget(max_deposit=30_000),
        deals=(Deal.JEONSE,),
    )
    assert RelaxationAction.BROADEN_DEALS not in applicable_relaxation_actions(jeonse_only)

    # Sale with sale cap only -> neither jeonse nor wolse is capped -> cannot broaden
    sale_only = SearchCriteria(
        commute_constraints=base.commute_constraints,
        budget=Budget(max_sale=80_000),
        deals=(Deal.SALE,),
    )
    assert RelaxationAction.BROADEN_DEALS not in applicable_relaxation_actions(sale_only)

    # No budget cap at all -> broadening to all deals (None) is allowed
    uncapped_wolse = SearchCriteria(
        commute_constraints=base.commute_constraints,
        budget=Budget(),
        deals=(Deal.WOLSE,),
    )
    assert RelaxationAction.BROADEN_DEALS in applicable_relaxation_actions(uncapped_wolse)
    broader_uncapped, desc_uncapped = apply_relaxation_action(
        uncapped_wolse, RelaxationAction.BROADEN_DEALS
    )
    assert broader_uncapped.deals is None
    assert "매매·전세·월세" in desc_uncapped
