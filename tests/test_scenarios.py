"""Tests for procedural Seoul housing-search scenario generation."""

from __future__ import annotations

import json
from pathlib import Path

from optihome.domain import (
    Deal,
    HousingType,
    Priority,
    TransportMode,
    serialize_domain,
)
from optihome.scenarios import (
    PromptStyle,
    ScenarioArchetype,
    generate_scenarios,
    scenario_from_jsonl_line,
    scenario_to_jsonl_line,
)
from optihome.scenarios.cli import main as cli_main
from optihome.scenarios.models import Workplace, WorkplaceSource
from optihome.scenarios.workplaces import (
    DEFAULT_WORKPLACE_BUILDING_TYPES,
    WorkplacePool,
    build_workplace_index,
    load_or_build_workplace_index,
)


def _juso_line(
    *,
    gu: str,
    dong: str,
    road: str,
    main_no: int,
    sub_no: int = 0,
    building_name: str = "",
    building_type: str = "업무시설",
    admin_dong: str = "",
) -> str:
    fields = [""] * 32
    fields[0] = "1168010100"
    fields[1] = "서울특별시"
    fields[2] = gu
    fields[3] = dong
    fields[4] = "116803122005"
    fields[5] = road
    fields[6] = "0"
    fields[7] = str(main_no)
    fields[8] = str(sub_no)
    fields[9] = "06236"
    fields[10] = "1168010100100010000000001"
    fields[11] = building_name
    fields[12] = building_type
    fields[13] = "1168064000"
    fields[14] = admin_dong or dong
    return "|".join(fields) + "\n"


def test_build_workplace_index_filters_residential_and_deduplicates(tmp_path: Path) -> None:
    juso_file = tmp_path / "match_build_seoul.txt"
    rows = [
        _juso_line(
            gu="강남구",
            dong="역삼동",
            road="테헤란로",
            main_no=152,
            building_name="강남파이낸스센터",
            building_type="업무시설",
        ),
        # Duplicate address should be deduplicated
        _juso_line(
            gu="강남구",
            dong="역삼동",
            road="테헤란로",
            main_no=152,
            building_name="강남파이낸스센터",
            building_type="업무시설",
        ),
        # Residential building must be excluded
        _juso_line(
            gu="강남구",
            dong="역삼동",
            road="테헤란로",
            main_no=200,
            building_name="역삼빌라",
            building_type="주택",
        ),
        # Non-hub workplace with sub-number
        _juso_line(
            gu="노원구",
            dong="상계동",
            road="동일로",
            main_no=1414,
            sub_no=5,
            building_name="노원메디컬센터",
            building_type="의료시설",
        ),
    ]
    juso_file.write_bytes("".join(rows).encode("cp949"))

    workplaces = build_workplace_index(juso_file)

    assert "주택" not in DEFAULT_WORKPLACE_BUILDING_TYPES
    assert len(workplaces) == 2
    assert {w.road_address for w in workplaces} == {
        "서울특별시 강남구 테헤란로 152",
        "서울특별시 노원구 동일로 1414-5",
    }
    assert all(w.source is WorkplaceSource.JUSO for w in workplaces)
    gfc = next(w for w in workplaces if w.gu == "강남구")
    assert gfc.building_name == "강남파이낸스센터"
    assert gfc.dong == "역삼동"


def test_load_or_build_workplace_index_caches_and_reuses_file(tmp_path: Path) -> None:
    juso_file = tmp_path / "match_build_seoul.txt"
    cache_file = tmp_path / "workplaces_cache.jsonl"
    juso_file.write_bytes(
        _juso_line(
            gu="영등포구",
            dong="여의도동",
            road="국제금융로",
            main_no=10,
            building_name="서울국제금융센터",
            building_type="업무시설",
        ).encode("cp949")
    )

    first = load_or_build_workplace_index(juso_file=juso_file, cache_path=cache_file)
    assert cache_file.exists()
    assert len(first) == 1

    # Remove the source Juso file: second call must serve from cache without failing.
    juso_file.unlink()
    second = load_or_build_workplace_index(juso_file=juso_file, cache_path=cache_file)
    assert second == first


def test_workplace_pool_samples_hybrid_deterministically_with_hub_weighting() -> None:
    hub = Workplace(
        query="서울특별시 강남구 테헤란로 152",
        road_address="서울특별시 강남구 테헤란로 152",
        gu="강남구",
        dong="역삼동",
        building_name="강남파이낸스센터",
        building_type="업무시설",
        source=WorkplaceSource.JUSO,
    )
    non_hub = Workplace(
        query="서울특별시 도봉구 도봉로 500",
        road_address="서울특별시 도봉구 도봉로 500",
        gu="도봉구",
        dong="창동",
        building_name="창동상가",
        building_type="근린생활시설",
        source=WorkplaceSource.JUSO,
    )
    pool = WorkplacePool(juso_workplaces=(hub, non_hub))

    import random

    seq_a = [pool.sample(random.Random(42 + i)) for i in range(40)]
    seq_b = [pool.sample(random.Random(42 + i)) for i in range(40)]
    assert seq_a == seq_b

    sources = {w.source for w in seq_a}
    assert WorkplaceSource.JUSO in sources
    assert WorkplaceSource.LANDMARK in sources

    # Over many draws from Juso, hub gu should appear more often than non-hub gu.
    rng = random.Random(123)
    juso_draws = [pool.sample(rng, prefer_source=WorkplaceSource.JUSO) for _ in range(200)]
    hub_count = sum(1 for w in juso_draws if w.gu == "강남구")
    assert hub_count > 100


def _sample_pool() -> WorkplacePool:
    juso = (
        Workplace(
            query="서울특별시 강남구 테헤란로 152",
            road_address="서울특별시 강남구 테헤란로 152",
            gu="강남구",
            dong="역삼동",
            building_name="강남파이낸스센터",
            building_type="업무시설",
            source=WorkplaceSource.JUSO,
        ),
        Workplace(
            query="서울특별시 영등포구 국제금융로 10",
            road_address="서울특별시 영등포구 국제금융로 10",
            gu="영등포구",
            dong="여의도동",
            building_name="서울국제금융센터",
            building_type="업무시설",
            source=WorkplaceSource.JUSO,
        ),
        Workplace(
            query="서울특별시 성동구 아차산로 17",
            road_address="서울특별시 성동구 아차산로 17",
            gu="성동구",
            dong="성수동1가",
            building_name="서울숲IT밸리",
            building_type="업무시설",
            source=WorkplaceSource.JUSO,
        ),
        Workplace(
            query="서울특별시 노원구 동일로 1414-5",
            road_address="서울특별시 노원구 동일로 1414-5",
            gu="노원구",
            dong="상계동",
            building_name="노원메디컬센터",
            building_type="의료시설",
            source=WorkplaceSource.JUSO,
        ),
    )
    return WorkplacePool(juso_workplaces=juso)


def test_generate_scenarios_is_deterministic_and_seed_sensitive() -> None:
    pool = _sample_pool()

    batch_a = generate_scenarios(count=25, seed=2026, workplace_pool=pool)
    batch_b = generate_scenarios(count=25, seed=2026, workplace_pool=pool)
    batch_c = generate_scenarios(count=25, seed=9999, workplace_pool=pool)

    assert batch_a == batch_b
    assert len(batch_a) == 25
    assert [s.prompt for s in batch_a] != [s.prompt for s in batch_c]
    assert len({s.id for s in batch_a}) == 25


def test_scenario_jsonl_roundtrip_and_canonical_expected_criteria() -> None:
    pool = _sample_pool()
    scenarios = generate_scenarios(count=20, seed=77, workplace_pool=pool)

    for scenario in scenarios:
        line = scenario_to_jsonl_line(scenario)
        assert "\n" not in line
        payload = json.loads(line)
        assert payload["schema_version"] == 1
        assert payload["id"] == scenario.id
        assert payload["seed"] == scenario.seed
        assert payload["archetype"] == scenario.archetype.value
        assert payload["style"] == scenario.style.value
        assert payload["prompt"] == scenario.prompt
        assert payload["expected_criteria"] == serialize_domain(scenario.expected_criteria)
        assert "scoring_hints" in payload
        assert "metadata" in payload

        restored = scenario_from_jsonl_line(line)
        assert restored == scenario


def test_archetype_invariants_and_full_domain_coverage() -> None:
    pool = _sample_pool()
    scenarios = generate_scenarios(count=250, seed=42, workplace_pool=pool)

    archetypes = {s.archetype for s in scenarios}
    assert archetypes == set(ScenarioArchetype)
    assert {s.style for s in scenarios} == set(PromptStyle)

    seen_housing: set[HousingType] = set()
    seen_deals: set[Deal] = set()
    seen_modes: set[TransportMode] = set()
    seen_priorities: set[Priority] = set()

    for s in scenarios:
        c = s.expected_criteria
        assert c.has_required_commute
        for cc in c.commute_constraints:
            seen_modes.add(cc.transport_mode)
            seen_priorities.add(cc.priority)
        if c.housing_types:
            seen_housing.update(c.housing_types)
        if c.deals:
            seen_deals.update(c.deals)

        if s.archetype is ScenarioArchetype.PARTIAL:
            assert s.metadata.omitted_fields
            has_omitted = (
                c.housing_types is None
                or c.deals is None
                or c.min_floor_space is None
                or (
                    c.budget.max_sale is None
                    and c.budget.max_deposit is None
                    and c.budget.max_monthly_rent is None
                )
            )
            assert has_omitted
        elif s.archetype is ScenarioArchetype.TIGHT:
            assert s.scoring_hints.expected_outcome_hint == "too_few"
        elif s.archetype is ScenarioArchetype.BROAD:
            assert s.scoring_hints.expected_outcome_hint == "too_many"
        elif s.archetype is ScenarioArchetype.DUAL_INCOME:
            assert len(c.commute_constraints) >= 2

    assert seen_housing == set(HousingType)
    assert seen_deals == set(Deal)
    assert seen_modes == set(TransportMode)
    assert seen_priorities == {Priority.REQUIRED, Priority.PREFERRED}


def test_prompt_invariants_no_unicode_sqm_and_quirk_alignment() -> None:
    pool = _sample_pool()
    scenarios = generate_scenarios(count=300, seed=101, workplace_pool=pool)

    seen_quirks: set[str] = set()
    seen_area_units: set[str] = set()

    for s in scenarios:
        assert s.prompt.strip()
        assert "㎡" not in s.prompt
        assert "단독" not in s.prompt
        assert "다가구" not in s.prompt
        seen_quirks.update(s.metadata.quirks)

        unit = s.scoring_hints.floor_space_unit
        if unit is not None:
            seen_area_units.add(unit)
        if unit == "m2":
            assert any(tok in s.prompt for tok in ("m^2", "m2", "제곱미터", "제곱"))
        elif unit == "pyeong":
            assert "평" in s.prompt

        if "banjeonse" in s.metadata.quirks:
            assert s.expected_criteria.deals == (Deal.WOLSE,)
            assert "반전세" in s.prompt

        if "exclusion" in s.metadata.quirks:
            assert s.expected_criteria.housing_types is not None
            assert 1 <= len(s.expected_criteria.housing_types) < len(HousingType)

        if "omitted_units" in s.metadata.quirks:
            b = s.expected_criteria.budget
            assert (
                b.max_sale is not None
                or b.max_deposit is not None
                or b.max_monthly_rent is not None
            )

        if s.expected_criteria.deals is None:
            b = s.expected_criteria.budget
            assert b.max_sale is None and b.max_deposit is None and b.max_monthly_rent is None

        if s.archetype is ScenarioArchetype.DUAL_INCOME:
            assert "혼자 살" not in s.prompt
            assert "자취할" not in s.prompt

        assert s.scoring_hints.destination_tokens

    assert {"m2", "pyeong"} <= seen_area_units
    assert {"banjeonse", "exclusion", "typo"} <= seen_quirks


def test_archetype_weights_configure_partial_mix() -> None:
    pool = _sample_pool()
    heavy_partial = generate_scenarios(
        count=100,
        seed=55,
        workplace_pool=pool,
        archetype_weights={
            ScenarioArchetype.PARTIAL: 0.85,
            ScenarioArchetype.STANDARD: 0.15,
        },
    )
    partial_count = sum(1 for s in heavy_partial if s.archetype is ScenarioArchetype.PARTIAL)
    assert partial_count >= 70


def test_cli_generates_valid_jsonl_file(tmp_path: Path) -> None:
    juso_file = tmp_path / "match_build_seoul.txt"
    cache_file = tmp_path / "workplaces_cache.jsonl"
    out_file = tmp_path / "scenarios.jsonl"
    juso_file.write_bytes(
        _juso_line(
            gu="강남구",
            dong="역삼동",
            road="테헤란로",
            main_no=152,
            building_name="강남파이낸스센터",
            building_type="업무시설",
        ).encode("cp949")
    )

    exit_code = cli_main(
        [
            "--count",
            "15",
            "--seed",
            "1234",
            "--output",
            str(out_file),
            "--juso-path",
            str(juso_file),
            "--cache-path",
            str(cache_file),
            "--archetypes",
            "standard,tight",
        ]
    )

    assert exit_code == 0
    lines = out_file.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 15
    parsed = [scenario_from_jsonl_line(line) for line in lines]
    assert {s.archetype for s in parsed} <= {ScenarioArchetype.STANDARD, ScenarioArchetype.TIGHT}
    assert all("㎡" not in s.prompt for s in parsed)


