"""Tests for SinglePoiSearchService orchestration without live network calls."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import pytest

from optihome.app.search import DestinationNotFoundError, SinglePoiSearchService
from optihome.domain import (
    Budget,
    Deal,
    GeocodedLocation,
    GeoPoint,
    HousingType,
    Precision,
    SearchCriteria,
    SearchOutcome,
    Transaction,
    TransportMode,
)


class _StubGeocoder:
    def __init__(self, location: GeocodedLocation | None) -> None:
        self._location = location

    def geocode(self, query: str) -> GeocodedLocation | None:
        return self._location


class _StubIsochroneProvider:
    def __init__(self, geometry: dict[str, Any]) -> None:
        self._geometry = geometry

    def get_isochrone(
        self,
        point: GeoPoint,
        max_travel_minutes: int,
        transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT,
    ) -> dict[str, Any]:
        return self._geometry


class _StubHousingRepo:
    def __init__(self, transactions: list[Transaction]) -> None:
        self._transactions = transactions

    def query_transactions_in_area(
        self,
        area_geojson: Mapping[str, Any],
        *,
        housing_types: Sequence[HousingType] | None = None,
        deals: Sequence[Deal] | None = None,
    ) -> list[Transaction]:
        return list(self._transactions)


def _sample_tx(location_id: int, amount: int = 30_000) -> Transaction:
    return Transaction(
        housing_type=HousingType.APARTMENT,
        deal=Deal.JEONSE,
        amount_manwon=amount,
        monthly_rent_manwon=0,
        floor_space=59.0,
        location_id=location_id,
        precision=Precision.JIBUN,
        lat=37.50 + location_id * 0.001,
        lon=127.03,
        sigungu="서울특별시 강남구 역삼동",
        jibun=str(location_id),
        road=f"테헤란로 {location_id}",
        building_name=f"아파트{location_id}",
        contract_date="2026-10-15",
    )


def test_single_poi_search_returns_candidates_isochrone_and_outcome() -> None:
    dest = GeocodedLocation(
        query="서울특별시 강남구 테헤란로 152",
        lat=37.5000263,
        lon=127.0365456,
        road_address="서울특별시 강남구 테헤란로 152",
    )
    iso: dict[str, Any] = {
        "type": "Polygon",
        "coordinates": [[[127.0, 37.49], [127.06, 37.49], [127.06, 37.52], [127.0, 37.49]]],
    }
    txs = [
        _sample_tx(1, amount=25_000),
        _sample_tx(1, amount=28_000),  # duplicate key -> merged into loc 1
        _sample_tx(2, amount=30_000),
        _sample_tx(3, amount=35_000),
        _sample_tx(4, amount=90_000),  # over budget -> excluded
    ]
    service = SinglePoiSearchService(
        geocoder=_StubGeocoder(dest),
        isochrone_provider=_StubIsochroneProvider(iso),
        housing_repo=_StubHousingRepo(txs),
    )

    result = service.search(
        SearchCriteria(
            destination_query="서울특별시 강남구 테헤란로 152",
            max_travel_minutes=30,
            budget=Budget(max_deposit=40_000),
        )
    )

    assert result.destination == dest
    assert result.isochrone_geojson == iso
    assert len(result.candidates) == 3
    assert result.total_matching_transactions == 4
    assert result.outcome is SearchOutcome.TARGET_REACHED


def test_single_poi_search_raises_when_destination_not_found() -> None:
    service = SinglePoiSearchService(
        geocoder=_StubGeocoder(None),
        isochrone_provider=_StubIsochroneProvider({"type": "Polygon", "coordinates": []}),
        housing_repo=_StubHousingRepo([]),
    )

    with pytest.raises(DestinationNotFoundError):
        service.search(
            SearchCriteria(
                destination_query="존재하지않는주소",
                max_travel_minutes=30,
                budget=Budget(),
            )
        )
