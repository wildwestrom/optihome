"""Seeded procedural sampler for Seoul housing-search scenarios."""

from __future__ import annotations

import random
from collections.abc import Mapping, Sequence

from optihome.domain import (
    Budget,
    CommuteConstraint,
    Deal,
    HousingType,
    Priority,
    SearchCriteria,
    TransportMode,
)
from optihome.scenarios.models import (
    PromptStyle,
    Scenario,
    ScenarioArchetype,
    ScenarioMetadata,
    ScoringHints,
    Workplace,
)
from optihome.scenarios.renderer import RenderPlan, render_prompt
from optihome.scenarios.workplaces import WorkplacePool

PYEONG_TO_M2: float = 3.305785

DEFAULT_ARCHETYPE_WEIGHTS: tuple[tuple[ScenarioArchetype, float], ...] = (
    (ScenarioArchetype.STANDARD, 0.35),
    (ScenarioArchetype.PARTIAL, 0.20),
    (ScenarioArchetype.TIGHT, 0.15),
    (ScenarioArchetype.BROAD, 0.15),
    (ScenarioArchetype.DUAL_INCOME, 0.15),
)

_ALL_HOUSING_SORTED: tuple[HousingType, ...] = tuple(
    sorted(HousingType, key=lambda h: h.value)
)
_ALL_DEALS_SORTED: tuple[Deal, ...] = tuple(sorted(Deal, key=lambda d: d.value))
_ALL_MODES: tuple[TransportMode, ...] = tuple(TransportMode)
_ALL_STYLES: tuple[PromptStyle, ...] = tuple(PromptStyle)

_SALE_NORMAL_STEPS: tuple[int, ...] = (
    20_000, 30_000, 40_000, 50_000, 60_000, 75_000, 90_000, 110_000, 130_000, 150_000, 200_000,
)
_JEONSE_NORMAL_STEPS: tuple[int, ...] = (
    5_000, 10_000, 15_000, 20_000, 30_000, 40_000, 50_000, 65_000, 80_000, 100_000,
)
_WOLSE_DEPOSIT_NORMAL_STEPS: tuple[int, ...] = (
    300, 500, 1_000, 2_000, 3_000, 5_000, 10_000, 20_000,
)
_WOLSE_RENT_NORMAL_STEPS: tuple[int, ...] = (
    35, 45, 55, 65, 80, 100, 120, 150, 200,
)
_BANJEONSE_DEPOSIT_STEPS: tuple[int, ...] = (
    10_000, 15_000, 20_000, 30_000, 40_000,
)
_BANJEONSE_RENT_STEPS: tuple[int, ...] = (
    20, 30, 40, 50, 60, 80,
)


def _pick_archetype(
    rng: random.Random,
    allowed_archetypes: Sequence[ScenarioArchetype] | None,
    archetype_weights: Mapping[ScenarioArchetype, float] | None,
) -> ScenarioArchetype:
    weight_map = dict(DEFAULT_ARCHETYPE_WEIGHTS)
    if archetype_weights is not None:
        weight_map = {k: float(v) for k, v in archetype_weights.items() if v > 0}
        if not weight_map:
            raise ValueError("archetype_weights must contain at least one positive weight.")

    if allowed_archetypes:
        allowed_set = tuple(dict.fromkeys(allowed_archetypes))
        choices = list(allowed_set)
        weights = [weight_map.get(a, 1.0) for a in choices]
        return rng.choices(choices, weights=weights, k=1)[0]

    choices = list(weight_map.keys())
    weights = list(weight_map.values())
    return rng.choices(choices, weights=weights, k=1)[0]


def _pick_commute_minutes(
    rng: random.Random,
    mode: TransportMode,
    archetype: ScenarioArchetype,
) -> int:
    if archetype is ScenarioArchetype.TIGHT:
        return rng.choice((5, 10, 12, 15))
    if archetype is ScenarioArchetype.BROAD:
        return rng.choice((55, 60, 75, 90))
    if mode is TransportMode.WALKING:
        return rng.choice((10, 15, 20, 25, 30))
    if mode is TransportMode.CYCLING:
        return rng.choice((15, 20, 25, 30, 35))
    return rng.choice((20, 25, 30, 35, 40, 45, 50, 60))


def _sample_commutes(
    rng: random.Random,
    pool: WorkplacePool,
    archetype: ScenarioArchetype,
) -> tuple[tuple[CommuteConstraint, ...], tuple[Workplace, ...], list[str]]:
    quirks: list[str] = []
    required_count = 2 if archetype is ScenarioArchetype.DUAL_INCOME else 1
    include_preferred = rng.random() < (0.25 if archetype is not ScenarioArchetype.PARTIAL else 0.15)

    constraints: list[CommuteConstraint] = []
    workplaces: list[Workplace] = []
    used_queries: set[str] = set()

    for idx in range(required_count):
        wp = pool.sample(rng, exclude_queries=used_queries)
        used_queries.add(wp.query)
        mode = rng.choice(_ALL_MODES)
        minutes = _pick_commute_minutes(rng, mode, archetype)
        label = "직장" if idx == 0 else "배우자 직장"
        constraints.append(
            CommuteConstraint(
                label=label,
                destination_query=wp.query,
                max_travel_minutes=minutes,
                priority=Priority.REQUIRED,
                transport_mode=mode,
            )
        )
        workplaces.append(wp)

    if required_count >= 2:
        quirks.append("dual_income")

    if include_preferred:
        wp = pool.sample(rng, exclude_queries=used_queries)
        used_queries.add(wp.query)
        mode = rng.choice(_ALL_MODES)
        minutes = _pick_commute_minutes(rng, mode, archetype)
        constraints.append(
            CommuteConstraint(
                label="선호 목적지",
                destination_query=wp.query,
                max_travel_minutes=minutes,
                priority=Priority.PREFERRED,
                transport_mode=mode,
            )
        )
        workplaces.append(wp)
        quirks.append("preferred_commute")

    return tuple(constraints), tuple(workplaces), quirks


def _sample_deals_and_budget(
    rng: random.Random,
    archetype: ScenarioArchetype,
    *,
    omit_deals: bool,
    omit_budget: bool,
) -> tuple[tuple[Deal, ...] | None, Budget, bool]:
    if omit_deals and omit_budget:
        return None, Budget(), False

    is_banjeonse = (
        not omit_deals
        and not omit_budget
        and archetype not in (ScenarioArchetype.TIGHT, ScenarioArchetype.BROAD)
        and rng.random() < 0.12
    )
    if is_banjeonse:
        deposit = rng.choice(_BANJEONSE_DEPOSIT_STEPS)
        rent = rng.choice(_BANJEONSE_RENT_STEPS)
        return (
            (Deal.WOLSE,),
            Budget(max_deposit=deposit, max_monthly_rent=rent),
            True,
        )

    if omit_deals:
        deals: tuple[Deal, ...] | None = None
        budget_deal_basis: tuple[Deal, ...] = (rng.choice(_ALL_DEALS_SORTED),)
    else:
        deal_count = 2 if (archetype is ScenarioArchetype.BROAD or rng.random() < 0.2) else 1
        picked = rng.sample(_ALL_DEALS_SORTED, k=deal_count)
        deals = tuple(sorted(picked, key=lambda d: d.value))
        budget_deal_basis = deals

    if omit_budget:
        return deals, Budget(), False

    max_sale: int | None = None
    max_deposit: int | None = None
    max_monthly_rent: int | None = None

    for deal in budget_deal_basis:
        if deal is Deal.SALE:
            if archetype is ScenarioArchetype.TIGHT:
                max_sale = rng.choice((8_000, 10_000, 15_000, 20_000))
            elif archetype is ScenarioArchetype.BROAD:
                max_sale = rng.choice((250_000, 300_000, 400_000, 500_000))
            else:
                max_sale = rng.choice(_SALE_NORMAL_STEPS)
        elif deal is Deal.JEONSE:
            if archetype is ScenarioArchetype.TIGHT:
                max_deposit = rng.choice((3_000, 5_000, 7_000, 9_000))
            elif archetype is ScenarioArchetype.BROAD:
                max_deposit = rng.choice((120_000, 150_000, 200_000, 250_000))
            else:
                max_deposit = rng.choice(_JEONSE_NORMAL_STEPS)
        elif deal is Deal.WOLSE:
            if archetype is ScenarioArchetype.TIGHT:
                wolse_dep = rng.choice((200, 300, 500))
                max_monthly_rent = rng.choice((20, 25, 30, 35))
            elif archetype is ScenarioArchetype.BROAD:
                wolse_dep = rng.choice((30_000, 50_000, 80_000))
                max_monthly_rent = rng.choice((250, 300, 400, 500))
            else:
                wolse_dep = rng.choice(_WOLSE_DEPOSIT_NORMAL_STEPS)
                max_monthly_rent = rng.choice(_WOLSE_RENT_NORMAL_STEPS)
            max_deposit = max(max_deposit, wolse_dep) if max_deposit is not None else wolse_dep

    return deals, Budget(
        max_sale=max_sale,
        max_deposit=max_deposit,
        max_monthly_rent=max_monthly_rent,
    ), False


def _sample_housing_types(
    rng: random.Random,
    archetype: ScenarioArchetype,
    *,
    omit: bool,
) -> tuple[tuple[HousingType, ...] | None, tuple[HousingType, ...]]:
    if omit:
        return None, ()

    use_exclusion = archetype is not ScenarioArchetype.BROAD and rng.random() < 0.2
    if use_exclusion:
        exc_count = rng.choice((1, 2))
        excluded = tuple(sorted(rng.sample(_ALL_HOUSING_SORTED, k=exc_count), key=lambda h: h.value))
        included = tuple(h for h in _ALL_HOUSING_SORTED if h not in excluded)
        return included, excluded

    if archetype is ScenarioArchetype.BROAD:
        count = rng.choice((2, 3, 4))
    else:
        count = rng.choices((1, 2, 3), weights=(0.55, 0.35, 0.10), k=1)[0]
    picked = tuple(sorted(rng.sample(_ALL_HOUSING_SORTED, k=count), key=lambda h: h.value))
    return picked, ()


def _sample_floor_space(
    rng: random.Random,
    archetype: ScenarioArchetype,
    *,
    omit: bool,
) -> tuple[float | None, str | None, int | None]:
    if omit:
        return None, None, None

    use_pyeong = rng.random() < 0.5
    if use_pyeong:
        if archetype is ScenarioArchetype.TIGHT:
            pyeong = rng.choice((30, 34, 40, 45))
        elif archetype is ScenarioArchetype.BROAD:
            pyeong = rng.choice((5, 7, 10))
        else:
            pyeong = rng.choice((6, 8, 10, 12, 15, 18, 20, 24, 25, 30, 34))
        return round(pyeong * PYEONG_TO_M2, 1), "pyeong", pyeong

    if archetype is ScenarioArchetype.TIGHT:
        m2 = float(rng.choice((85, 100, 115, 135)))
    elif archetype is ScenarioArchetype.BROAD:
        m2 = float(rng.choice((15, 20, 25)))
    else:
        m2 = float(rng.choice((18, 25, 33, 40, 49, 59, 74, 84, 99, 114)))
    return m2, "m2", None


def _expected_outcome_hint(archetype: ScenarioArchetype) -> str | None:
    if archetype is ScenarioArchetype.TIGHT:
        return "too_few"
    if archetype is ScenarioArchetype.BROAD:
        return "too_many"
    return None


def generate_scenario(
    *,
    scenario_id: str,
    seed: int,
    workplace_pool: WorkplacePool,
    archetype: ScenarioArchetype | None = None,
    allowed_archetypes: Sequence[ScenarioArchetype] | None = None,
    archetype_weights: Mapping[ScenarioArchetype, float] | None = None,
) -> Scenario:
    """Generate a single deterministic ``Scenario`` from ``seed``."""
    rng = random.Random(seed)
    chosen_archetype = archetype or _pick_archetype(rng, allowed_archetypes, archetype_weights)
    style = rng.choice(_ALL_STYLES)

    omitted_fields: list[str] = []
    if chosen_archetype is ScenarioArchetype.PARTIAL:
        omittable = ("budget", "deals", "housing_types", "min_floor_space")
        k = rng.choice((1, 2, 3))
        omitted_fields = sorted(rng.sample(omittable, k=k))
        # Budget fields in OptiHome are deal-specific (max_sale/max_deposit/max_monthly_rent),
        # so omitting deals must also omit budget to avoid contradicting expected_criteria.deals=None.
        if "deals" in omitted_fields and "budget" not in omitted_fields:
            omitted_fields = sorted([*omitted_fields, "budget"])
    else:
        # Even in non-partial prompts, floor space is sometimes naturally omitted.
        omit_area_prob = (
            0.5
            if chosen_archetype is ScenarioArchetype.BROAD
            else (0.25 if chosen_archetype is ScenarioArchetype.STANDARD else 0.0)
        )
        if omit_area_prob > 0.0 and rng.random() < omit_area_prob:
            omitted_fields.append("min_floor_space")

    commutes, workplaces, quirks = _sample_commutes(rng, workplace_pool, chosen_archetype)
    deals, budget, is_banjeonse = _sample_deals_and_budget(
        rng,
        chosen_archetype,
        omit_deals="deals" in omitted_fields,
        omit_budget="budget" in omitted_fields,
    )
    housing_types, excluded_housing = _sample_housing_types(
        rng,
        chosen_archetype,
        omit="housing_types" in omitted_fields,
    )
    min_floor_space, floor_space_unit, pyeong_value = _sample_floor_space(
        rng,
        chosen_archetype,
        omit="min_floor_space" in omitted_fields,
    )

    has_budget = (
        budget.max_sale is not None
        or budget.max_deposit is not None
        or budget.max_monthly_rent is not None
    )
    omitted_units = has_budget and rng.random() < (
        0.45 if style in (PromptStyle.TERSE, PromptStyle.MESSY) else 0.15
    )
    colloquial_flavor = style in (PromptStyle.CASUAL, PromptStyle.MESSY) and rng.random() < 0.25
    inject_typo = style is PromptStyle.MESSY and rng.random() < 0.45

    criteria = SearchCriteria(
        commute_constraints=commutes,
        budget=budget,
        housing_types=housing_types,
        deals=deals,
        min_floor_space=min_floor_space,
    )
    plan = RenderPlan(
        criteria=criteria,
        workplaces=workplaces,
        style=style,
        floor_space_unit=floor_space_unit,
        pyeong_value=pyeong_value,
        excluded_housing_types=excluded_housing,
        is_banjeonse=is_banjeonse,
        omitted_units=omitted_units,
        colloquial_flavor=colloquial_flavor,
        inject_typo=inject_typo,
    )
    prompt, typo_applied = render_prompt(plan, rng)

    if is_banjeonse:
        quirks.append("banjeonse")
    if excluded_housing:
        quirks.append("exclusion")
    if omitted_units:
        quirks.append("omitted_units")
    if colloquial_flavor:
        quirks.append("colloquial_flavor")
    if typo_applied:
        quirks.append("typo")
    if floor_space_unit == "pyeong":
        quirks.append("pyeong_unit")
    elif floor_space_unit == "m2":
        quirks.append("m2_unit")

    return Scenario(
        id=scenario_id,
        seed=seed,
        archetype=chosen_archetype,
        style=style,
        prompt=prompt,
        expected_criteria=criteria,
        scoring_hints=ScoringHints(
            floor_space_unit=floor_space_unit,
            destination_tokens=tuple(wp.destination_tokens for wp in workplaces),
            expected_outcome_hint=_expected_outcome_hint(chosen_archetype),
        ),
        metadata=ScenarioMetadata(
            workplace_sources=tuple(wp.source for wp in workplaces),
            omitted_fields=tuple(sorted(omitted_fields)),
            quirks=tuple(sorted(set(quirks))),
        ),
    )


def generate_scenarios(
    *,
    count: int,
    seed: int = 42,
    workplace_pool: WorkplacePool | None = None,
    archetypes: Sequence[ScenarioArchetype] | None = None,
    archetype_weights: Mapping[ScenarioArchetype, float] | None = None,
    id_prefix: str = "seoul",
) -> list[Scenario]:
    """Generate ``count`` deterministic Seoul housing-search scenarios."""
    if count < 0:
        raise ValueError(f"count must be non-negative, got {count}")

    pool = workplace_pool if workplace_pool is not None else WorkplacePool.from_default_sources()
    master_rng = random.Random(seed)
    width = max(4, len(str(count)))

    scenarios: list[Scenario] = []
    for idx in range(1, count + 1):
        item_seed = master_rng.randrange(0, 2**31)
        scenario_id = f"{id_prefix}-{idx:0{width}d}"
        scenarios.append(
            generate_scenario(
                scenario_id=scenario_id,
                seed=item_seed,
                workplace_pool=pool,
                allowed_archetypes=archetypes,
                archetype_weights=archetype_weights,
            )
        )
    return scenarios
