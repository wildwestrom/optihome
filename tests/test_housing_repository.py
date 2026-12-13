"""Tests for the HousingDBRepository adapter backed by data_layer.housing.HousingDB."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
from housing import write_db

from optihome.adapters.housing_db import HousingDBRepository
from optihome.domain import Deal, HousingType, Precision


def _build_sample_db(path: Path) -> Path:
    locations = pd.DataFrame(
        [
            {
                "id": 1,
                "sigungu": "서울특별시 강남구 역삼동",
                "jibun": "100",
                "road": "테헤란로 1",
                "lat": 37.50,
                "lon": 127.03,
                "precision": "jibun",
            },
            {
                "id": 2,
                "sigungu": "서울특별시 강남구 역삼동",
                "jibun": "101",
                "road": "테헤란로 2",
                "lat": 37.501,
                "lon": 127.031,
                "precision": "road_addr",
            },
            {
                "id": 3,
                "sigungu": "서울특별시 강남구 역삼동",
                "jibun": "10*",
                "road": "테헤란로",
                "lat": 37.502,
                "lon": 127.032,
                "precision": "road_dong",
            },
            {
                "id": 4,
                "sigungu": "서울특별시 강남구 역삼동",
                "jibun": "",
                "road": "테헤란로",
                "lat": 37.503,
                "lon": 127.033,
                "precision": "road",
            },
            {
                "id": 5,
                "sigungu": "서울특별시 강남구 역삼동",
                "jibun": "",
                "road": "",
                "lat": 37.504,
                "lon": 127.034,
                "precision": "dong",
            },
            {
                "id": 6,
                "sigungu": "서울특별시 강남구 역삼동",
                "jibun": "999",
                "road": "없음",
                "lat": float("nan"),
                "lon": float("nan"),
                "precision": "none",
            },
            {
                "id": 7,
                "sigungu": "부산광역시 해운대구 우동",
                "jibun": "1",
                "road": "해운대로 1",
                "lat": 35.16,
                "lon": 129.16,
                "precision": "jibun",
            },
            {
                "id": 8,
                "sigungu": "서울특별시 강남구 역삼동",
                "jibun": "108",
                "road": "테헤란로 8",
                "lat": 37.505,
                "lon": 127.035,
                "precision": "road_dong",
            },
        ]
    )
    transactions = pd.DataFrame(
        [
            {
                "location_id": 1,
                "housing_type": "apartment",
                "deal": "jeonse",
                "amount_manwon": 40_000,
                "monthly_rent_manwon": 0,
                "area_m2": 59.5,
                "floor": 5,
                "building_name": "역삼아파트",
                "build_year": 2015,
                "contract_date": "2026-10-01",
            },
            {
                "location_id": 1,
                "housing_type": "apartment",
                "deal": "jeonse",
                "amount_manwon": 42_000,
                "monthly_rent_manwon": 0,
                "area_m2": 59.5,
                "floor": 8,
                "building_name": "역삼아파트",
                "build_year": 2015,
                "contract_date": "2026-10-15",
            },
            {
                "location_id": 2,
                "housing_type": "villa",
                "deal": "wolse",
                "amount_manwon": 5_000,
                "monthly_rent_manwon": 80,
                "area_m2": 33.0,
                "floor": 2,
                "building_name": "역삼빌라",
                "build_year": 2018,
                "contract_date": "2026-10-10",
            },
            {
                "location_id": 3,
                "housing_type": "villa",
                "deal": "sale",
                "amount_manwon": 90_000,
                "monthly_rent_manwon": 0,
                "area_m2": None,
                "floor": None,
                "building_name": None,
                "build_year": 2005,
                "contract_date": "2026-10-11",
            },
            {
                "location_id": 4,
                "housing_type": "officetel",
                "deal": "wolse",
                "amount_manwon": 1_000,
                "monthly_rent_manwon": 70,
                "area_m2": 22.0,
                "floor": 4,
                "building_name": "역삼오피스텔",
                "build_year": 2020,
                "contract_date": "2026-10-12",
            },
            {
                "location_id": 5,
                "housing_type": "villa",
                "deal": "jeonse",
                "amount_manwon": 20_000,
                "monthly_rent_manwon": 0,
                "area_m2": 40.0,
                "floor": 3,
                "building_name": None,
                "build_year": 2012,
                "contract_date": "2026-10-13",
            },
            {
                "location_id": 6,
                "housing_type": "apartment",
                "deal": "sale",
                "amount_manwon": 50_000,
                "monthly_rent_manwon": 0,
                "area_m2": 84.0,
                "floor": 10,
                "building_name": "미지오코딩",
                "build_year": 2010,
                "contract_date": "2026-10-14",
            },
            {
                "location_id": 7,
                "housing_type": "apartment",
                "deal": "jeonse",
                "amount_manwon": 30_000,
                "monthly_rent_manwon": 0,
                "area_m2": 84.0,
                "floor": 12,
                "building_name": "부산아파트",
                "build_year": 2019,
                "contract_date": "2026-10-15",
            },
            {
                "location_id": 8,
                "housing_type": "detached",
                "deal": "sale",
                "amount_manwon": 85_000,
                "monthly_rent_manwon": 0,
                "area_m2": 120.0,
                "floor": None,
                "building_name": "역삼단독주택",
                "build_year": 2000,
                "contract_date": "2026-10-16",
            },
        ]
    )
    write_db(str(path), locations, transactions)
    return path


GANGNAM_BOX = {
    "type": "Polygon",
    "coordinates": [
        [
            [127.00, 37.49],
            [127.06, 37.49],
            [127.06, 37.52],
            [127.00, 37.52],
            [127.00, 37.49],
        ]
    ],
}


def test_housing_db_repository_queries_polygon_and_preserves_all_precisions(tmp_path: Path) -> None:
    db_path = _build_sample_db(tmp_path / "sample.sqlite")
    repo = HousingDBRepository(db_path=db_path)

    txs = repo.query_transactions_in_area(GANGNAM_BOX)

    # 6 supported transactions inside Gangnam box
    # (loc 1 has 2 txs, locs 2..5 have 1 each; loc 6 is none, loc 7 is Busan, loc 8 is detached)
    assert len(txs) == 6
    assert all(tx.building_name != "역삼단독주택" for tx in txs)
    assert {tx.housing_type for tx in txs} <= {
        HousingType.APARTMENT,
        HousingType.VILLA,
        HousingType.OFFICETEL,
    }
    precisions = {tx.precision for tx in txs}
    assert precisions == {
        Precision.JIBUN,
        Precision.ROAD_ADDR,
        Precision.ROAD_DONG,
        Precision.ROAD,
        Precision.DONG,
    }

    # Same location produces the same deterministic location_id
    loc1_txs = [tx for tx in txs if tx.building_name == "역삼아파트"]
    assert len(loc1_txs) == 2
    assert loc1_txs[0].location_id == loc1_txs[1].location_id

    # Distinct locations produce distinct location_ids
    assert len({tx.location_id for tx in txs}) == 5


def test_housing_db_repository_respects_none_vs_empty_filters(tmp_path: Path) -> None:
    db_path = _build_sample_db(tmp_path / "sample.sqlite")
    repo = HousingDBRepository(db_path=db_path)

    assert repo.query_transactions_in_area(GANGNAM_BOX, housing_types=[]) == []
    assert repo.query_transactions_in_area(GANGNAM_BOX, deals=[]) == []

    apts = repo.query_transactions_in_area(
        GANGNAM_BOX,
        housing_types=[HousingType.APARTMENT],
        deals=[Deal.JEONSE],
    )
    assert len(apts) == 2
    assert all(tx.housing_type is HousingType.APARTMENT and tx.deal is Deal.JEONSE for tx in apts)


def test_housing_db_repository_excludes_detached_records_with_diagnostics(tmp_path: Path) -> None:
    db_path = _build_sample_db(tmp_path / "sample.sqlite")
    repo = HousingDBRepository(db_path=db_path)

    query_res = repo.query_transactions_with_diagnostics(GANGNAM_BOX)
    assert len(query_res.transactions) == 6
    assert query_res.raw_record_count == 6
    assert query_res.excluded_precision_none == 0
    assert all(tx.building_name != "역삼단독주택" for tx in query_res.transactions)
