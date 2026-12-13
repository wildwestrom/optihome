"""Tests for partial-unit (세대분리형 / 부분임대 / 쉐어하우스) classification and filtering."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd

from optihome.domain import (
    Budget,
    Candidate,
    Deal,
    HousingType,
    LiveListing,
    Precision,
    SearchCriteria,
    Transaction,
    UnitScope,
    classify_unit_scope,
    deserialize_search_criteria,
    effective_monthly_cost_240,
    filter_live_listings,
    serialize_domain,
)


def _apt_tx(
    *,
    location_id: int = 1,
    deal: Deal = Deal.WOLSE,
    amount_manwon: int = 1_000,
    monthly_rent_manwon: int = 163,
    floor_space: float = 125.41,
    peer_median_effective_240: int | None = 216_000,
    contract_date: str = "2026-06-27",
) -> Transaction:
    return Transaction(
        housing_type=HousingType.APARTMENT,
        deal=deal,
        amount_manwon=amount_manwon,
        monthly_rent_manwon=monthly_rent_manwon,
        floor_space=floor_space,
        location_id=location_id,
        precision=Precision.JIBUN,
        lat=37.500,
        lon=127.050,
        sigungu="서울특별시 강남구 역삼동",
        jibun="754",
        road="선릉로 324",
        building_name="강남센트럴아이파크",
        contract_date=contract_date,
        lease_months=24,
        peer_median_effective_240=peer_median_effective_240,
    )


def _listing(
    *,
    article_id: str,
    deal: Deal = Deal.WOLSE,
    housing_type: HousingType = HousingType.APARTMENT,
    amount_manwon: int = 2_000,
    monthly_rent_manwon: int = 150,
    floor_space_m2: float = 84.98,
    feature: str | None = None,
) -> LiveListing:
    return LiveListing(
        article_id=article_id,
        housing_type=housing_type,
        deal=deal,
        amount_manwon=amount_manwon,
        monthly_rent_manwon=monthly_rent_manwon,
        floor_space_m2=floor_space_m2,
        floor_info="10/25",
        building_name="테스트단지 101동",
        complex_id="1001",
        listing_url=f"https://fin.land.naver.com/articles/{article_id}",
        broker_office="테스트공인중개사",
        feature=feature,
    )


def test_classify_unit_scope_matches_lean_spec() -> None:
    assert effective_monthly_cost_240(1_000, 163) == 40_120
    assert effective_monthly_cost_240(30_000, 0) == 30_000

    # Sale is always whole-unit regardless of keyword or peer median.
    assert (
        classify_unit_scope(
            Deal.SALE, 175_000, 0, peer_median_effective_240=500_000, has_partial_unit_keyword=True
        )
        is UnitScope.WHOLE_UNIT
    )

    # Rentals with explicit keyword are partial-unit.
    assert (
        classify_unit_scope(Deal.WOLSE, 2_000, 150, has_partial_unit_keyword=True)
        is UnitScope.PARTIAL_UNIT
    )
    assert (
        classify_unit_scope(Deal.JEONSE, 19_000, 0, has_partial_unit_keyword=True)
        is UnitScope.PARTIAL_UNIT
    )

    # Rentals strictly below 50% of same-building peer median are partial-unit.
    assert (
        classify_unit_scope(Deal.WOLSE, 1_000, 163, peer_median_effective_240=216_000)
        is UnitScope.PARTIAL_UNIT
    )
    assert (
        classify_unit_scope(Deal.JEONSE, 30_000, 0, peer_median_effective_240=120_000)
        is UnitScope.PARTIAL_UNIT
    )

    # At or above 50% of peer median, or missing peer median without keyword, is whole-unit.
    assert (
        classify_unit_scope(Deal.JEONSE, 60_000, 0, peer_median_effective_240=120_000)
        is UnitScope.WHOLE_UNIT
    )
    assert (
        classify_unit_scope(Deal.WOLSE, 50_000, 150, peer_median_effective_240=100_000)
        is UnitScope.WHOLE_UNIT
    )
    assert (
        classify_unit_scope(Deal.WOLSE, 2_000, 150, peer_median_effective_240=None)
        is UnitScope.WHOLE_UNIT
    )


def test_candidate_from_transactions_excludes_partial_unit_by_default_and_allows_opt_in() -> None:
    split_wolse_tx = _apt_tx(
        location_id=1,
        deal=Deal.WOLSE,
        amount_manwon=1_000,
        monthly_rent_manwon=163,
        peer_median_effective_240=216_000,
    )
    normal_wolse_tx = _apt_tx(
        location_id=2,
        deal=Deal.WOLSE,
        amount_manwon=2_000,
        monthly_rent_manwon=150,
        peer_median_effective_240=45_000,
    )
    no_peers_tx = _apt_tx(
        location_id=3,
        deal=Deal.WOLSE,
        amount_manwon=2_000,
        monthly_rent_manwon=150,
        peer_median_effective_240=None,
    )

    default_candidates = Candidate.from_transactions(
        [HousingType.APARTMENT],
        [Deal.WOLSE],
        Budget(max_deposit=2_000, max_monthly_rent=500),
        60.0,
        [split_wolse_tx, normal_wolse_tx, no_peers_tx],
    )
    assert sorted(c.location_id for c in default_candidates) == [2, 3]

    opt_in_candidates = Candidate.from_transactions(
        [HousingType.APARTMENT],
        [Deal.WOLSE],
        Budget(max_deposit=2_000, max_monthly_rent=500),
        60.0,
        [split_wolse_tx, normal_wolse_tx, no_peers_tx],
        include_partial_unit=True,
    )
    assert sorted(c.location_id for c in opt_in_candidates) == [1, 2, 3]


def test_filter_live_listings_excludes_partial_unit_rentals_and_keeps_whole_units() -> None:
    partial_listings = [
        _listing(article_id="p1", feature="명문. 세대분리형 원룸 컨디션 좋음"),
        _listing(article_id="p2", feature="직매물. 분리세대원룸. 귀한월세. 풀옵션"),
        _listing(article_id="p3", feature="분리형세대 1룸 시스템에어컨및풀옵션"),
        _listing(article_id="p4", feature="엔젤.부분임대 중 방3,풀 옵션"),
        _listing(article_id="p5", feature="쉐어하우스 방1 화장실1 관리비포함"),
        _listing(article_id="p6", feature="주인직매물.원룸.완벽한독립세대"),
        _listing(article_id="p7", feature="역세권 깔끔한 45p 중 11p 사용 분리형 구조"),
        _listing(article_id="p8", feature="원룸, 9호선 흑석역 초인접, 여학생 우선"),
    ]
    whole_listings = [
        _listing(article_id="w1", feature="분리형 투룸 구조, 채광 좋음"),
        _listing(article_id="w2", feature="거실 방1 확장, 내부 올수리"),
        _listing(
            article_id="w3",
            housing_type=HousingType.OFFICETEL,
            floor_space_m2=28.5,
            feature="주방 분리형 원룸 풀옵션",
        ),
    ]
    all_listings = partial_listings + whole_listings

    criteria_default = SearchCriteria(
        commute_constraints=(),
        deals=(Deal.WOLSE,),
        budget=Budget(max_deposit=3_000, max_monthly_rent=500),
    )
    kept_default = filter_live_listings(all_listings, criteria=criteria_default)
    assert [item.article_id for item in kept_default] == ["w1", "w2", "w3"]

    criteria_opt_in = SearchCriteria(
        commute_constraints=(),
        deals=(Deal.WOLSE,),
        budget=Budget(max_deposit=3_000, max_monthly_rent=500),
        include_partial_unit=True,
    )
    kept_opt_in = filter_live_listings(all_listings, criteria=criteria_opt_in)
    assert len(kept_opt_in) == len(all_listings)


def test_filter_live_listings_keeps_split_unit_sales_as_whole_unit() -> None:
    sale_split = _listing(
        article_id="s1",
        deal=Deal.SALE,
        amount_manwon=175_000,
        monthly_rent_manwon=0,
        floor_space_m2=84.98,
        feature="신축6년, 깔끔, 2룸과 1룸으로 된 세대분리형",
    )
    criteria = SearchCriteria(
        commute_constraints=(),
        deals=(Deal.SALE,),
        budget=Budget(max_sale=200_000),
        min_floor_space=60.0,
    )
    kept = filter_live_listings([sale_split], criteria=criteria)
    assert [item.article_id for item in kept] == ["s1"]


def test_build_housing_db_peer_median_and_legacy_db_fallback(tmp_path: Path) -> None:
    import importlib.util

    from housing import HousingDB, write_db

    script_path = (
        Path(__file__).resolve().parents[1] / "data_layer" / "scripts" / "build_housing_db.py"
    )
    spec = importlib.util.spec_from_file_location("build_housing_db", script_path)
    assert spec is not None and spec.loader is not None
    build_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build_mod)
    compute_peer_median_effective_240 = build_mod.compute_peer_median_effective_240

    locs = pd.DataFrame(
        [
            {
                "id": 1,
                "sigungu": "서울특별시 강남구 역삼동",
                "jibun": "754",
                "road": "선릉로 324",
                "lat": 37.5,
                "lon": 127.05,
                "precision": "jibun",
            }
        ]
    )
    tx = pd.DataFrame(
        [
            {
                "location_id": 1,
                "housing_type": "apartment",
                "deal": "wolse",
                "amount_manwon": 120_000,
                "monthly_rent_manwon": 200,
                "area_m2": 125.4,
                "floor": 18,
                "building_name": "강남센트럴아이파크",
                "build_year": 2020,
                "contract_date": "2026-10-03",
                "lease_months": 24,
            },
            {
                "location_id": 1,
                "housing_type": "apartment",
                "deal": "wolse",
                "amount_manwon": 50_000,
                "monthly_rent_manwon": 700,
                "area_m2": 125.4,
                "floor": 9,
                "building_name": "강남센트럴아이파크",
                "build_year": 2020,
                "contract_date": "2026-06-23",
                "lease_months": 24,
            },
            {
                "location_id": 1,
                "housing_type": "apartment",
                "deal": "wolse",
                "amount_manwon": 1_000,
                "monthly_rent_manwon": 163,
                "area_m2": 125.4,
                "floor": 27,
                "building_name": "강남센트럴아이파크",
                "build_year": 2020,
                "contract_date": "2026-06-27",
                "lease_months": 24,
            },
        ]
    )
    tx["peer_median_effective_240"] = compute_peer_median_effective_240(tx)
    # Sorted effective_240: [40_120, 168_000, 218_000] -> median 168_000
    assert list(tx["peer_median_effective_240"]) == [168_000, 168_000, 168_000]

    polygon = {
        "type": "Polygon",
        "coordinates": [[[127.0, 37.4], [127.1, 37.4], [127.1, 37.6], [127.0, 37.6], [127.0, 37.4]]],
    }
    db_path = tmp_path / "housing.sqlite"
    write_db(str(db_path), locs, tx)
    rows = HousingDB(str(db_path)).get_prices(polygon, deals=["wolse"])
    assert len(rows) == 3
    assert all(r.peer_median_effective_240 == 168_000 for r in rows)

    # Legacy DB without peer_median_effective_240 column should still load cleanly as None.
    legacy_path = tmp_path / "legacy.sqlite"
    write_db(str(legacy_path), locs, tx)
    with sqlite3.connect(legacy_path) as conn:
        conn.execute("ALTER TABLE transactions DROP COLUMN peer_median_effective_240")
        conn.commit()
    legacy_rows = HousingDB(str(legacy_path)).get_prices(polygon, deals=["wolse"])
    assert len(legacy_rows) == 3
    assert all(r.peer_median_effective_240 is None for r in legacy_rows)


def test_criteria_serialization_roundtrip_and_backward_compat() -> None:
    criteria = SearchCriteria(commute_constraints=(), budget=Budget(), include_partial_unit=True)
    payload = serialize_domain(criteria)
    assert isinstance(payload, dict)
    assert payload["include_partial_unit"] is True
    assert deserialize_search_criteria(payload).include_partial_unit is True

    # Legacy payloads without include_partial_unit default to False.
    del payload["include_partial_unit"]
    assert deserialize_search_criteria(payload).include_partial_unit is False
