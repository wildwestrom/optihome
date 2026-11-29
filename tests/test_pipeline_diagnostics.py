"""Tests for ontology and pipeline diagnostics surfaced across lossy seams."""

from __future__ import annotations

import json
import math
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Self

import pandas as pd
import pytest
from housing import write_db

from optihome.adapters import (
    CachedGeocoder,
    CachedIsochroneProvider,
    CachedNeighborhoodAssessor,
    FallbackGeocoder,
    GeminiLLMClient,
    GeminiNeighborhoodAssessor,
    HousingDBRepository,
    JevClassifier,
    NaverGeocoder,
    SqliteApiCache,
    TravelTimeGeocoder,
    TravelTimeIsochroneProvider,
)
from optihome.app.runtime import OptiHomeRuntime
from optihome.app.search import SearchService
from optihome.app.wizard import WizardState
from optihome.domain import (
    Budget,
    Candidate,
    ClassificationChoiceDiagnostics,
    CommuteConstraint,
    ConstraintUpdate,
    Deal,
    DroppedFieldDiagnostic,
    ErrorDiagnostics,
    FilterCascadeCounts,
    FilterDimensionCounts,
    GeocodedLocation,
    GeoJsonSummary,
    GeoPoint,
    HousingType,
    NeighborhoodAssessment,
    NeighborhoodAssessmentStatus,
    Precision,
    Priority,
    QuestionTopic,
    RelaxationAction,
    RelaxationDecision,
    RelaxationFeedback,
    RelaxationMode,
    RelaxationStatus,
    RunContext,
    SearchCriteria,
    SearchOutcome,
    Transaction,
    TransactionFunnel,
    TransportMode,
    candidate_key,
    canonical_json,
    serialize_domain,
    summarize_geojson,
)
from optihome.ports import ClassificationError, LLMError, NeighborhoodAssessmentError


def _sample_tx(
    location_id: int,
    *,
    housing_type: HousingType = HousingType.APARTMENT,
    deal: Deal = Deal.JEONSE,
    amount_manwon: int = 30_000,
    monthly_rent_manwon: int = 0,
    floor_space: float | None = 59.5,
) -> Transaction:
    return Transaction(
        housing_type=housing_type,
        deal=deal,
        amount_manwon=amount_manwon,
        monthly_rent_manwon=monthly_rent_manwon,
        floor_space=floor_space,
        location_id=location_id,
        precision=Precision.JIBUN,
        lat=37.50,
        lon=127.03,
        sigungu="서울특별시 강남구 역삼동",
        jibun=str(location_id),
        road=f"테헤란로 {location_id}",
        building_name=f"테스트아파트 {location_id}",
        contract_date="2026-10-15",
    )


def test_summarize_geojson_metrics_for_polygon_multipolygon_and_empty() -> None:
    assert summarize_geojson(None) is None

    polygon: dict[str, Any] = {
        "type": "Polygon",
        "coordinates": [
            [[127.0, 37.4], [127.2, 37.4], [127.2, 37.6], [127.0, 37.6], [127.0, 37.4]],
            [[127.05, 37.45], [127.1, 37.45], [127.1, 37.5], [127.05, 37.45]],
        ],
    }
    poly_summary = summarize_geojson(polygon)
    assert poly_summary == GeoJsonSummary(
        geometry_type="Polygon",
        polygon_count=1,
        ring_count=2,
        vertex_count=9,
        bbox=(127.0, 37.4, 127.2, 37.6),
    )

    multipolygon: dict[str, Any] = {
        "type": "MultiPolygon",
        "coordinates": [
            [[[126.9, 37.45], [127.0, 37.45], [127.0, 37.55], [126.9, 37.45]]],
            [
                [[127.1, 37.5], [127.3, 37.5], [127.3, 37.7], [127.1, 37.5]],
                [[127.15, 37.55], [127.2, 37.55], [127.2, 37.6], [127.15, 37.55]],
            ],
        ],
    }
    multi_summary = summarize_geojson(multipolygon)
    assert multi_summary == GeoJsonSummary(
        geometry_type="MultiPolygon",
        polygon_count=2,
        ring_count=3,
        vertex_count=12,
        bbox=(126.9, 37.45, 127.3, 37.7),
    )

    empty_poly: dict[str, Any] = {"type": "Polygon", "coordinates": []}
    assert summarize_geojson(empty_poly) == GeoJsonSummary(
        geometry_type="Polygon",
        polygon_count=0,
        ring_count=0,
        vertex_count=0,
        bbox=None,
    )

    serialized = serialize_domain(poly_summary)
    assert serialized == {
        "geometry_type": "Polygon",
        "polygon_count": 1,
        "ring_count": 2,
        "vertex_count": 9,
        "bbox": [127.0, 37.4, 127.2, 37.6],
    }
    assert "coordinates" not in canonical_json(poly_summary)


def test_run_context_and_error_diagnostics_preserve_exception_cause_and_traceback() -> None:
    with pytest.raises(ValueError, match="run_id"):
        RunContext(run_id="   ", step_number=1)
    with pytest.raises(ValueError, match="step_number"):
        RunContext(run_id="run-1", step_number=0)

    ctx = RunContext(run_id="run-123", step_number=2)
    try:
        try:
            raise KeyError("underlying_missing")
        except KeyError as root:
            raise RuntimeError("outer seam failure") from root
    except RuntimeError as outer:
        diag = ErrorDiagnostics.from_exception(outer, run_context=ctx)

    assert diag.error_type == "RuntimeError"
    assert diag.message == "outer seam failure"
    assert diag.cause_type == "KeyError"
    assert diag.cause_message == "'underlying_missing'"
    assert diag.run_id == "run-123"
    assert diag.step_number == 2
    assert "Traceback (most recent call last):" in diag.traceback
    assert "KeyError: 'underlying_missing'" in diag.traceback
    assert "RuntimeError: outer seam failure" in diag.traceback

    encoded = serialize_domain(diag)
    assert encoded["error_type"] == "RuntimeError"
    assert encoded["cause_type"] == "KeyError"
    assert encoded["run_id"] == "run-123"
    assert encoded["step_number"] == 2


def test_candidate_from_transactions_with_diagnostics_tracks_cascade_and_independent_failures() -> None:
    # 7 geocoded records inside polygon (+ 2 excluded for Precision.NONE upstream -> 9 raw)
    txs = [
        # 1: passes all filters
        _sample_tx(1, housing_type=HousingType.APARTMENT, deal=Deal.JEONSE, amount_manwon=35_000, floor_space=60.0),
        # 2: same candidate key, passes all filters
        _sample_tx(1, housing_type=HousingType.APARTMENT, deal=Deal.JEONSE, amount_manwon=38_000, floor_space=65.0),
        # 3: fails HousingType ONLY (passes deal, budget, floor_space)
        _sample_tx(2, housing_type=HousingType.VILLA, deal=Deal.JEONSE, amount_manwon=25_000, floor_space=70.0),
        # 4: fails HousingType AND Budget AND FloorSpace (tests independent vs cascade!)
        _sample_tx(3, housing_type=HousingType.OFFICETEL, deal=Deal.JEONSE, amount_manwon=90_000, floor_space=25.0),
        # 5: fails Deal ONLY (passes housing_type, budget(sale None), floor_space)
        _sample_tx(4, housing_type=HousingType.APARTMENT, deal=Deal.SALE, amount_manwon=80_000, floor_space=84.0),
        # 6: fails Budget ONLY
        _sample_tx(5, housing_type=HousingType.APARTMENT, deal=Deal.JEONSE, amount_manwon=55_000, floor_space=75.0),
        # 7: fails FloorSpace ONLY (NaN)
        _sample_tx(6, housing_type=HousingType.APARTMENT, deal=Deal.JEONSE, amount_manwon=30_000, floor_space=math.nan),
    ]

    result = Candidate.from_transactions_with_diagnostics(
        housing_types=(HousingType.APARTMENT,),
        deals=(Deal.JEONSE,),
        budget=Budget(max_deposit=40_000),
        min_floor_space=50.0,
        transactions=iter(txs),
        raw_record_count=9,
        excluded_precision_none=2,
    )

    assert len(result.candidates) == 1
    assert result.candidates[0].transaction_count == 2
    assert result.funnel == TransactionFunnel(
        raw_record_count=9,
        excluded_precision_none=2,
        geocoded_count=7,
        sequential_cascade=FilterCascadeCounts(
            input_count=7,
            after_housing_type=5,  # dropped 2 (villa, officetel)
            after_deal=4,          # dropped 1 (sale)
            after_budget=3,        # dropped 1 (55_000)
            after_floor_space=2,   # dropped 1 (NaN)
        ),
        independent_failures=FilterDimensionCounts(
            housing_type=2,  # tx 3, 4
            deal=1,          # tx 5
            budget=2,        # tx 4 (90_000), tx 6 (55_000)
            floor_space=2,   # tx 4 (25.0), tx 7 (NaN)
        ),
        surviving_transaction_count=2,
        candidate_count=1,
    )
    assert result.funnel.sequential_cascade.dropped == FilterDimensionCounts(
        housing_type=2,
        deal=1,
        budget=1,
        floor_space=1,
    )

    # Empty housing_types still measures independent failures across all transactions
    empty_res = Candidate.from_transactions_with_diagnostics(
        housing_types=(),
        deals=(Deal.JEONSE,),
        budget=Budget(max_deposit=40_000),
        min_floor_space=50.0,
        transactions=txs,
    )
    assert empty_res.candidates == []
    assert empty_res.funnel.sequential_cascade.after_housing_type == 0
    assert empty_res.funnel.independent_failures == FilterDimensionCounts(
        housing_type=7,
        deal=1,
        budget=2,
        floor_space=2,
    )


def _build_funnel_db(db_path: Path) -> Path:
    locations = pd.DataFrame(
        [
            {"id": 1, "sigungu": "서울특별시 강남구 역삼동", "jibun": "1", "road": "테헤란로 1", "lat": 37.501, "lon": 127.02, "precision": "jibun"},
            {"id": 2, "sigungu": "서울특별시 강남구 역삼동", "jibun": "2", "road": "테헤란로 2", "lat": 37.502, "lon": 127.02, "precision": "jibun"},
            {"id": 3, "sigungu": "서울특별시 강남구 역삼동", "jibun": "3", "road": "테헤란로 3", "lat": 37.503, "lon": 127.02, "precision": "jibun"},
            {"id": 4, "sigungu": "서울특별시 강남구 역삼동", "jibun": "4", "road": "테헤란로 4", "lat": 37.504, "lon": 127.02, "precision": "jibun"},
            {"id": 5, "sigungu": "서울특별시 강남구 역삼동", "jibun": "5", "road": "테헤란로 5", "lat": 37.505, "lon": 127.02, "precision": "jibun"},
            # Row inside polygon whose geocoding precision is 'none'
            {"id": 6, "sigungu": "서울특별시 강남구 역삼동", "jibun": "6", "road": "테헤란로 6", "lat": 37.506, "lon": 127.02, "precision": "none"},
        ]
    )
    transactions = pd.DataFrame(
        [
            {"location_id": 1, "housing_type": "apartment", "deal": "jeonse", "amount_manwon": 35_000, "monthly_rent_manwon": 0, "area_m2": 60.0, "floor": 5, "building_name": "A1", "build_year": 2020, "contract_date": "2026-10-15"},
            {"location_id": 2, "housing_type": "villa", "deal": "jeonse", "amount_manwon": 25_000, "monthly_rent_manwon": 0, "area_m2": 60.0, "floor": 3, "building_name": "V1", "build_year": 2019, "contract_date": "2026-10-14"},
            {"location_id": 3, "housing_type": "apartment", "deal": "sale", "amount_manwon": 80_000, "monthly_rent_manwon": 0, "area_m2": 84.0, "floor": 7, "building_name": "A2", "build_year": 2018, "contract_date": "2026-10-13"},
            {"location_id": 4, "housing_type": "apartment", "deal": "jeonse", "amount_manwon": 65_000, "monthly_rent_manwon": 0, "area_m2": 84.0, "floor": 8, "building_name": "A3", "build_year": 2017, "contract_date": "2026-10-12"},
            {"location_id": 5, "housing_type": "officetel", "deal": "wolse", "amount_manwon": 5_000, "monthly_rent_manwon": 120, "area_m2": 24.0, "floor": 4, "building_name": "O1", "build_year": 2021, "contract_date": "2026-10-11"},
            {"location_id": 6, "housing_type": "apartment", "deal": "jeonse", "amount_manwon": 30_000, "monthly_rent_manwon": 0, "area_m2": 59.0, "floor": 2, "building_name": "Ungeocoded", "build_year": 2020, "contract_date": "2026-10-10"},
        ]
    )
    write_db(str(db_path), locations, transactions)
    return db_path


class _SimpleStubGeocoder:
    def __init__(self, locations: dict[str, GeocodedLocation]) -> None:
        self._locations = locations

    def geocode(self, query: str) -> GeocodedLocation | None:
        return self._locations.get(query)


class _SimpleStubIsochrone:
    def __init__(self, polygons: dict[tuple[float, float], dict[str, Any]]) -> None:
        self._polygons = polygons

    def get_isochrone(
        self,
        point: GeoPoint,
        max_travel_minutes: int,
        transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT,
    ) -> dict[str, Any]:
        return self._polygons[(point.lat, point.lon)]


def test_housing_db_and_search_service_expose_full_polygon_funnel_and_run_context(
    tmp_path: Path,
) -> None:
    db_path = _build_funnel_db(tmp_path / "funnel.sqlite")
    repo = HousingDBRepository(db_path=db_path)
    box = {
        "type": "Polygon",
        "coordinates": [[[127.0, 37.49], [127.05, 37.49], [127.05, 37.52], [127.0, 37.52], [127.0, 37.49]]],
    }

    query_res = repo.query_transactions_with_diagnostics(box)
    assert query_res.raw_record_count == 6
    assert query_res.excluded_precision_none == 1
    assert len(query_res.transactions) == 5

    dest = GeocodedLocation(query="Work", lat=37.50, lon=127.02)
    service = SearchService(
        geocoder=_SimpleStubGeocoder({"Work": dest}),
        isochrone_provider=_SimpleStubIsochrone({(37.50, 127.02): box}),
        housing_repo=repo,
    )
    criteria = SearchCriteria(
        commute_constraints=(
            CommuteConstraint(
                label="Work",
                destination_query="Work",
                max_travel_minutes=20,
                priority=Priority.REQUIRED,
            ),
        ),
        budget=Budget(max_deposit=40_000),
        housing_types=(HousingType.APARTMENT,),
        deals=(Deal.JEONSE,),
        min_floor_space=50.0,
    )

    result = service.search(criteria, run_context=RunContext(run_id="run-s2", step_number=4))
    assert len(result.candidates) == 1
    assert result.outcome is SearchOutcome.TOO_FEW
    assert result.diagnostics is not None
    assert result.diagnostics.run_id == "run-s2"
    assert result.diagnostics.step_number == 4
    assert result.diagnostics.intersection_summary == GeoJsonSummary(
        geometry_type="Polygon",
        polygon_count=1,
        ring_count=1,
        vertex_count=5,
        bbox=(127.0, 37.49, 127.05, 37.52),
    )
    assert result.diagnostics.filter_funnel == TransactionFunnel(
        raw_record_count=6,
        excluded_precision_none=1,
        geocoded_count=5,
        sequential_cascade=FilterCascadeCounts(
            input_count=5,
            after_housing_type=3,  # loc 1, 3, 4 (dropped villa loc 2, officetel loc 5)
            after_deal=2,          # loc 1, 4 (dropped sale loc 3)
            after_budget=1,        # loc 1 (dropped 65_000 loc 4)
            after_floor_space=1,   # loc 1 (60.0 >= 50.0)
        ),
        independent_failures=FilterDimensionCounts(
            housing_type=2,  # loc 2, 5
            deal=2,          # loc 3 (sale), loc 5 (wolse)
            budget=1,        # loc 4 (65_000; loc 5 deposit 5_000 <= 40_000 and max_monthly_rent is None)
            floor_space=1,   # loc 5 (24.0 < 50.0)
        ),
        surviving_transaction_count=1,
        candidate_count=1,
    )
    assert "coordinates" not in canonical_json(result.diagnostics)

    # Disjoint required isochrones record empty intersection diagnostics without querying DB
    west = GeocodedLocation(query="West", lat=37.50, lon=126.85)
    east = GeocodedLocation(query="East", lat=37.50, lon=127.15)
    disjoint_service = SearchService(
        geocoder=_SimpleStubGeocoder({"West": west, "East": east}),
        isochrone_provider=_SimpleStubIsochrone(
            {
                (37.50, 126.85): {"type": "Polygon", "coordinates": [[[126.8, 37.49], [126.9, 37.49], [126.9, 37.51], [126.8, 37.49]]]},
                (37.50, 127.15): {"type": "Polygon", "coordinates": [[[127.1, 37.49], [127.2, 37.49], [127.2, 37.51], [127.1, 37.49]]]},
            }
        ),
        housing_repo=repo,
    )
    empty_res = disjoint_service.search(
        SearchCriteria(
            commute_constraints=(
                CommuteConstraint(label="W", destination_query="West", max_travel_minutes=15),
                CommuteConstraint(label="E", destination_query="East", max_travel_minutes=15),
            ),
            budget=Budget(),
        ),
        run_context=RunContext(run_id="run-s2", step_number=5),
    )
    assert empty_res.diagnostics is not None
    assert empty_res.diagnostics.run_id == "run-s2"
    assert empty_res.diagnostics.step_number == 5
    assert empty_res.diagnostics.intersection_summary is None
    assert empty_res.diagnostics.filter_funnel == TransactionFunnel()


def test_geocoder_fallback_and_cache_expose_provider_and_hit_miss_diagnostics(
    tmp_path: Path,
) -> None:
    def naver_http(url: str, _headers: dict[str, str]) -> dict[str, Any]:
        if "Teheran" in url:
            return {
                "status": "OK",
                "addresses": [
                    {
                        "roadAddress": "서울특별시 강남구 테헤란로 152",
                        "jibunAddress": "서울특별시 강남구 역삼동 737",
                        "x": "127.0365",
                        "y": "37.5000",
                    }
                ],
            }
        return {"status": "OK", "addresses": []}

    class _FakeTTGeoClient:
        def geocoding(self, *, query: str, within_countries: list[str], limit: int) -> dict[str, Any]:
            if query == "Gangnam Station":
                return {
                    "type": "FeatureCollection",
                    "features": [
                        {
                            "type": "Feature",
                            "geometry": {"type": "Point", "coordinates": [127.0276, 37.4979]},
                            "properties": {"label": "Gangnam Station, Seoul"},
                        }
                    ],
                }
            return {"type": "FeatureCollection", "features": []}

    cache = SqliteApiCache(tmp_path / "geo_cache.sqlite")
    naver = NaverGeocoder(client_id="id", client_secret="secret", http_get=naver_http)
    traveltime = TravelTimeGeocoder(client_factory=lambda: _FakeTTGeoClient())
    fallback = FallbackGeocoder((naver, traveltime))
    cached = CachedGeocoder(inner=fallback, cache=cache)

    # 1. Primary hit (cache miss)
    res_primary = cached.geocode_with_diagnostics("Teheran")
    assert res_primary.location is not None
    assert res_primary.diagnostics.provider == "naver"
    assert res_primary.diagnostics.provider_role == "primary"
    assert res_primary.diagnostics.cache_hit is False
    assert res_primary.diagnostics.found is True
    assert res_primary.diagnostics.attempted_providers == ("naver",)

    # 2. Primary cache hit retains matched provider & role
    res_primary_cached = cached.geocode_with_diagnostics("  teheran ")
    assert res_primary_cached.location == res_primary.location
    assert res_primary_cached.diagnostics.cache_hit is True
    assert res_primary_cached.diagnostics.provider == "naver"
    assert res_primary_cached.diagnostics.provider_role == "primary"

    # 3. Primary miss -> fallback hit (cache miss)
    res_fallback = cached.geocode_with_diagnostics("Gangnam Station")
    assert res_fallback.location is not None
    assert res_fallback.diagnostics.provider == "traveltime"
    assert res_fallback.diagnostics.provider_role == "fallback"
    assert res_fallback.diagnostics.cache_hit is False
    assert res_fallback.diagnostics.attempted_providers == ("naver", "traveltime")

    # 4. Fallback cache hit retains matched provider & role
    res_fallback_cached = cached.geocode_with_diagnostics("gangnam   station")
    assert res_fallback_cached.location == res_fallback.location
    assert res_fallback_cached.diagnostics.cache_hit is True
    assert res_fallback_cached.diagnostics.provider == "traveltime"
    assert res_fallback_cached.diagnostics.provider_role == "fallback"

    # 5. Both miss -> not found, not cached
    res_miss = cached.geocode_with_diagnostics("Unknown Place")
    assert res_miss.location is None
    assert res_miss.diagnostics.found is False
    assert res_miss.diagnostics.cache_hit is False
    assert res_miss.diagnostics.provider is None
    assert res_miss.diagnostics.attempted_providers == ("naver", "traveltime")

    # 6. Legacy cache payload without provider keys degrades cleanly on hit
    cache.set(
        CachedGeocoder.NAMESPACE,
        "legacy query",
        {"query": "Legacy Query", "lat": 37.51, "lon": 127.04, "road_address": "Legacy", "jibun_address": ""},
    )
    res_legacy = cached.geocode_with_diagnostics("Legacy Query")
    assert res_legacy.location is not None
    assert res_legacy.diagnostics.cache_hit is True
    assert res_legacy.diagnostics.provider is None


def test_isochrone_and_neighborhood_cache_seams_expose_hit_miss_and_metrics(
    tmp_path: Path,
) -> None:
    iso_geom = {
        "type": "Polygon",
        "coordinates": [[[127.0, 37.49], [127.06, 37.49], [127.06, 37.52], [127.0, 37.52], [127.0, 37.49]]],
    }

    class _FakeTTIsoClient:
        def __init__(self) -> None:
            self.calls = 0

        def time_map_geojson(self, **_kwargs: Any) -> dict[str, Any]:
            self.calls += 1
            return {"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": iso_geom}]}

    cache = SqliteApiCache(tmp_path / "iso_assess.sqlite")
    tt_client = _FakeTTIsoClient()
    cached_iso = CachedIsochroneProvider(
        inner=TravelTimeIsochroneProvider(client_factory=lambda: tt_client),
        cache=cache,
    )

    iso_miss = cached_iso.get_isochrone_with_diagnostics(GeoPoint(lat=37.5, lon=127.03), 25)
    assert iso_miss.geometry == iso_geom
    assert iso_miss.diagnostics.cache_hit is False
    assert iso_miss.diagnostics.geometry_summary == GeoJsonSummary(
        geometry_type="Polygon",
        polygon_count=1,
        ring_count=1,
        vertex_count=5,
        bbox=(127.0, 37.49, 127.06, 37.52),
    )
    assert "coordinates" not in canonical_json(iso_miss.diagnostics)
    assert tt_client.calls == 1

    iso_hit = cached_iso.get_isochrone_with_diagnostics(GeoPoint(lat=37.5, lon=127.03), 25)
    assert iso_hit.diagnostics.cache_hit is True
    assert iso_hit.diagnostics.geometry_summary == iso_miss.diagnostics.geometry_summary
    assert tt_client.calls == 1

    # Neighborhood assessor captures dropped blank items + cache hit/miss
    raw_assess = json.dumps(
        {
            "summary": "Convenient station area.",
            "highlights": ["Subway access", "   "],
            "concerns": ["", "Traffic noise"],
        }
    )

    class _FakeGemini:
        def __init__(self) -> None:
            self.models = SimpleNamespace(generate_content=lambda **_kw: SimpleNamespace(text=raw_assess))

    cand = Candidate(
        location_id=10,
        housing_type=HousingType.APARTMENT,
        deal=Deal.JEONSE,
        precision=Precision.JIBUN,
        transaction_count=2,
        lat=37.5,
        lon=127.03,
        address="서울특별시 강남구 역삼동 10",
    )
    crit = SearchCriteria(commute_constraints=(), budget=Budget())
    cached_assessor = CachedNeighborhoodAssessor(
        inner=GeminiNeighborhoodAssessor(client_factory=lambda: _FakeGemini()),
        cache=cache,
    )

    assess_miss = cached_assessor.assess_with_diagnostics(cand, criteria=crit)
    assert assess_miss.assessment == NeighborhoodAssessment(
        summary="Convenient station area.",
        highlights=("Subway access",),
        concerns=("Traffic noise",),
    )
    assert assess_miss.diagnostics.cache_hit is False
    assert assess_miss.diagnostics.outcome == "ready"
    assert assess_miss.diagnostics.raw_text == raw_assess
    assert assess_miss.diagnostics.dropped_fields == (
        DroppedFieldDiagnostic(field="highlights[1]", raw_value="   ", reason="blank_item"),
        DroppedFieldDiagnostic(field="concerns[0]", raw_value="", reason="blank_item"),
    )

    assess_hit = cached_assessor.assess_with_diagnostics(cand, criteria=crit)
    assert assess_hit.assessment == assess_miss.assessment
    assert assess_hit.diagnostics.cache_hit is True
    assert assess_hit.diagnostics.outcome == "ready"


def test_gemini_llm_diagnostics_record_raw_output_prompt_payload_and_dropped_fields() -> None:
    from optihome.adapters._gemini import GeminiError

    raw_payload = {
        "commute_constraints": [
            {
                "label": "BlankPlace",
                "destination_query": "   ",
                "max_travel_minutes": 30,
                "priority": "required",
                "transport_mode": "public_transport",
            },
            {
                "label": "Work",
                "destination_query": "Gangnam Station",
                "max_travel_minutes": 25,
                "priority": "required",
                "transport_mode": "public_transport",
            },
        ],
        "budget_max_sale": 0,
        "budget_max_deposit": -100,
        "budget_max_monthly_rent": 0,
        "housing_types": [],
        "deals": [],
        "min_floor_space": -5.0,
        "clear_budget_sale": False,
        "clear_budget_deposit": False,
        "clear_budget_monthly_rent": False,
        "clear_housing_types": False,
        "clear_deals": False,
        "clear_min_floor_space": False,
    }
    raw_text = json.dumps(raw_payload)
    fake_client = SimpleNamespace(
        models=SimpleNamespace(generate_content=lambda **_kw: SimpleNamespace(text=raw_text))
    )
    llm = GeminiLLMClient(client_factory=lambda: fake_client)

    criteria = SearchCriteria(commute_constraints=(), budget=Budget())
    res = llm.parse_constraints_with_diagnostics(
        "Gangnam Station 25m",
        current_criteria=criteria,
        current_topic=QuestionTopic.COMMUTE,
    )

    assert len(res.value.commute_constraints) == 1
    assert res.value.commute_constraints[0].destination_query == "Gangnam Station"
    assert res.value.budget_max_sale is None
    assert res.value.budget_max_deposit is None
    assert res.value.budget_max_monthly_rent is None
    assert res.value.housing_types is None
    assert res.value.deals is None
    assert res.value.min_floor_space is None

    assert res.diagnostics.operation == "constraint parsing"
    assert res.diagnostics.raw_text == raw_text
    assert res.diagnostics.prompt_payload is not None
    assert res.diagnostics.prompt_payload["user_reply"] == "Gangnam Station 25m"
    assert res.diagnostics.dropped_fields == (
        DroppedFieldDiagnostic(
            field="commute_constraints[0]",
            raw_value={
                "label": "BlankPlace",
                "destination_query": "   ",
                "max_travel_minutes": 30,
                "priority": "required",
                "transport_mode": "public_transport",
            },
            reason="blank_destination_query",
        ),
        DroppedFieldDiagnostic(field="budget_max_sale", raw_value=0, reason="non_positive_bound"),
        DroppedFieldDiagnostic(
            field="budget_max_deposit", raw_value=-100, reason="non_positive_bound"
        ),
        DroppedFieldDiagnostic(
            field="budget_max_monthly_rent", raw_value=0, reason="non_positive_bound"
        ),
        DroppedFieldDiagnostic(field="housing_types", raw_value=[], reason="empty_list"),
        DroppedFieldDiagnostic(field="deals", raw_value=[], reason="empty_list"),
        DroppedFieldDiagnostic(
            field="min_floor_space", raw_value=-5.0, reason="non_positive_bound"
        ),
    )

    # Relaxation parsing prefixes nested dropped fields and captures raw_text
    relax_raw = json.dumps(
        {
            "accept_relaxed": False,
            "revert_actions": [],
            "lock_actions": [],
            "willing_actions": ["expand_commute"],
            "constraint_update": {
                "commute_constraints": [],
                "budget_max_deposit": -1,
            },
        }
    )
    relax_llm = GeminiLLMClient(
        client_factory=lambda: SimpleNamespace(
            models=SimpleNamespace(generate_content=lambda **_kw: SimpleNamespace(text=relax_raw))
        )
    )
    relax_res = relax_llm.parse_relaxation_reply_with_diagnostics(
        "willing commute",
        current_criteria=criteria,
        pending_relaxation=None,
        locked_actions=frozenset(),
    )
    assert relax_res.diagnostics.raw_text == relax_raw
    assert relax_res.diagnostics.dropped_fields == (
        DroppedFieldDiagnostic(
            field="constraint_update.budget_max_deposit",
            raw_value=-1,
            reason="non_positive_bound",
        ),
    )

    # Prompt generation diagnostics preserve raw_text and prompt_payload
    prompt_llm = GeminiLLMClient(
        client_factory=lambda: SimpleNamespace(
            models=SimpleNamespace(
                generate_content=lambda **_kw: SimpleNamespace(text="  What budget works for you? ")
            )
        )
    )
    prompt_res = prompt_llm.generate_prompt_with_diagnostics(
        topic=QuestionTopic.BUDGET,
        outcome=SearchOutcome.TOO_MANY,
        criteria=criteria,
        candidate_count=18,
    )
    assert prompt_res.value == "What budget works for you?"
    assert prompt_res.diagnostics.raw_text == "  What budget works for you? "
    assert prompt_res.diagnostics.prompt_payload is not None
    assert prompt_res.diagnostics.prompt_payload["candidate_count"] == 18

    # Validation error preserves prompt_payload and raw_text on GeminiError cause
    err_llm = GeminiLLMClient(
        client_factory=lambda: SimpleNamespace(
            models=SimpleNamespace(generate_content=lambda **_kw: SimpleNamespace(text="not-json"))
        )
    )
    with pytest.raises(LLMError) as exc_info:
        err_llm.parse_constraints_with_diagnostics(
            "bad",
            current_criteria=criteria,
            current_topic=QuestionTopic.BUDGET,
        )
    assert isinstance(exc_info.value.__cause__, GeminiError)
    assert exc_info.value.__cause__.raw_text == "not-json"
    assert exc_info.value.__cause__.prompt_payload is not None
    assert exc_info.value.__cause__.prompt_payload["user_reply"] == "bad"


def test_jev_classifier_diagnostics_retain_per_label_confidence_and_probabilities() -> None:
    class _FakeChoiceClient:
        def __init__(self, choices: dict[str, Any]) -> None:
            self._choices = choices

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def system_one(self, *, state: Any, questions: Any, model: str | None = None) -> Any:
            return SimpleNamespace(choices=self._choices)

    ticks = iter([10.0, 10.075, 20.0, 20.12])
    topic_client = _FakeChoiceClient(
        {
            "next_topic": SimpleNamespace(
                choice="budget",
                confidence=0.72,
                probabilities={"budget": 0.72, "housing_type": 0.20, "floor_space": 0.08},
            )
        }
    )
    classifier = JevClassifier(client_factory=lambda: topic_client, clock=lambda: next(ticks))
    criteria = SearchCriteria(commute_constraints=(), budget=Budget())

    topic_res = classifier.choose_next_topic_with_diagnostics(
        available_topics=[QuestionTopic.BUDGET, QuestionTopic.HOUSING_TYPE, QuestionTopic.FLOOR_SPACE],
        criteria=criteria,
        candidate_count=40,
        last_user_text="Gangnam",
    )
    assert topic_res.topic is QuestionTopic.BUDGET
    assert topic_res.diagnostics.operation == "choose_next_topic"
    assert topic_res.diagnostics.duration_ms == pytest.approx(75.0)
    assert topic_res.diagnostics.choices["next_topic"] == ClassificationChoiceDiagnostics(
        question="next_topic",
        choice="budget",
        confidence=0.72,
        probabilities={"budget": 0.72, "housing_type": 0.20, "floor_space": 0.08},
    )

    relax_client = _FakeChoiceClient(
        {
            "relaxation_action": SimpleNamespace(
                choice="expand_commute",
                confidence=0.81,
                probabilities={"expand_commute": 0.81, "increase_budget": 0.19},
            ),
            "relaxation_mode": SimpleNamespace(
                choice="auto_apply",
                confidence=0.66,
                probabilities={"auto_apply": 0.66, "propose": 0.34},
            ),
        }
    )
    relax_classifier = JevClassifier(client_factory=lambda: relax_client, clock=lambda: next(ticks))
    relax_res = relax_classifier.choose_relaxation_with_diagnostics(
        available_actions=[RelaxationAction.EXPAND_COMMUTE, RelaxationAction.INCREASE_BUDGET],
        criteria=criteria,
        candidate_count=1,
    )
    assert relax_res.decision == RelaxationDecision(
        action=RelaxationAction.EXPAND_COMMUTE,
        mode=RelaxationMode.AUTO_APPLY,
    )
    assert relax_res.diagnostics.duration_ms == pytest.approx(120.0)
    assert relax_res.diagnostics.choices["relaxation_action"].probabilities == {
        "expand_commute": 0.81,
        "increase_budget": 0.19,
    }
    assert relax_res.diagnostics.choices["relaxation_mode"].confidence == 0.66

    # Out-of-range topic still raises ClassificationError while preserving probability map
    bad_client = _FakeChoiceClient(
        {
            "next_topic": SimpleNamespace(
                choice="floor_space",
                confidence=0.95,
                probabilities={"floor_space": 0.95, "budget": 0.05},
            )
        }
    )
    bad_classifier = JevClassifier(client_factory=lambda: bad_client)
    with pytest.raises(ClassificationError) as err_info:
        bad_classifier.choose_next_topic_with_diagnostics(
            available_topics=[QuestionTopic.BUDGET],
            criteria=criteria,
            candidate_count=20,
        )
    assert err_info.value.diagnostics is not None
    assert err_info.value.diagnostics.choices["next_topic"].probabilities == {
        "floor_space": 0.95,
        "budget": 0.05,
    }


def _poll_runtime(runtime: OptiHomeRuntime, state: WizardState) -> WizardState:
    deadline = time.monotonic() + 3.0
    while state.relaxation_status is RelaxationStatus.RUNNING and time.monotonic() < deadline:
        time.sleep(0.01)
        state = runtime.poll_relaxation(state)
    return state


def test_runtime_correlates_turn_diagnostics_and_background_relaxation_thread(
    tmp_path: Path,
) -> None:
    db_path = _build_funnel_db(tmp_path / "corr_housing.sqlite")
    cache_path = tmp_path / "corr_cache.sqlite"
    small_box = {
        "type": "Polygon",
        "coordinates": [[[127.0, 37.5005], [127.05, 37.5005], [127.05, 37.5015], [127.0, 37.5015], [127.0, 37.5005]]],
    }
    wide_box = {
        "type": "Polygon",
        "coordinates": [[[127.0, 37.49], [127.05, 37.49], [127.05, 37.52], [127.0, 37.52], [127.0, 37.49]]],
    }

    def naver_http(_url: str, _headers: dict[str, str]) -> dict[str, Any]:
        return {
            "status": "OK",
            "addresses": [
                {
                    "roadAddress": "서울특별시 강남구 테헤란로 152",
                    "jibunAddress": "서울특별시 강남구 역삼동 737",
                    "x": "127.02",
                    "y": "37.50",
                }
            ],
        }

    class _TTIso:
        def time_map_geojson(self, *, arrival_searches: list[Any], **_kw: Any) -> dict[str, Any]:
            geom = wide_box if arrival_searches[0].travel_time >= 1500 else small_box
            return {"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": geom}]}

    llm_responses = iter(
        [
            json.dumps(
                {
                    "commute_constraints": [
                        {
                            "label": "Work",
                            "destination_query": "서울특별시 강남구 테헤란로 152",
                            "max_travel_minutes": 10,
                            "priority": "required",
                            "transport_mode": "public_transport",
                        }
                    ],
                    "budget_max_deposit": -50,  # silently dropped!
                }
            ),
            "Results are sparse; looking into options.",
            "Expanded commute to 25 minutes found more homes.",
        ]
    )

    class _SeqGemini:
        def __init__(self) -> None:
            self.models = SimpleNamespace(
                generate_content=lambda **_kw: SimpleNamespace(text=next(llm_responses))
            )

    observed_threads: list[str] = []

    class _ThreadSpyJev:
        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def system_one(self, **_kwargs: Any) -> Any:
            observed_threads.append(threading.current_thread().name)
            return SimpleNamespace(
                choices={
                    "relaxation_action": SimpleNamespace(
                        choice="expand_commute",
                        confidence=0.88,
                        probabilities={"expand_commute": 0.88, "broaden_deals": 0.12},
                    ),
                    "relaxation_mode": SimpleNamespace(
                        choice="auto_apply",
                        confidence=0.77,
                        probabilities={"auto_apply": 0.77, "propose": 0.23},
                    ),
                }
            )

    assessor = GeminiNeighborhoodAssessor(
        client_factory=lambda: SimpleNamespace(
            models=SimpleNamespace(
                generate_content=lambda **_kw: SimpleNamespace(
                    text=json.dumps({"summary": "Great area.", "highlights": ["Transit"], "concerns": []})
                )
            )
        )
    )

    with OptiHomeRuntime(
        cache_path=cache_path,
        housing_db_path=db_path,
        geocoder=FallbackGeocoder((NaverGeocoder(client_id="id", client_secret="sec", http_get=naver_http),)),
        isochrone_provider=TravelTimeIsochroneProvider(client_factory=lambda: _TTIso()),
        llm=GeminiLLMClient(client_factory=lambda: _SeqGemini()),
        classifier=JevClassifier(client_factory=lambda: _ThreadSpyJev()),
        neighborhood_assessor=assessor,
    ) as runtime:
        state = runtime.initial_state(run_id="run-corr-1")
        assert state.step_number == 1

        turn1 = runtime.handle_reply(state, "Work at 테헤란로 152 within 10m")
        assert turn1.run_id == "run-corr-1"
        assert turn1.step_number == 2
        assert turn1.resolved_outcome is SearchOutcome.TOO_FEW
        assert turn1.turn_diagnostics is not None
        assert turn1.turn_diagnostics.run_id == "run-corr-1"
        assert turn1.turn_diagnostics.step_number == 1
        assert len(turn1.turn_diagnostics.llm_calls) == 2
        assert turn1.turn_diagnostics.llm_calls[0].dropped_fields == (
            DroppedFieldDiagnostic(
                field="budget_max_deposit",
                raw_value=-50,
                reason="non_positive_bound",
            ),
        )
        assert turn1.turn_diagnostics.search_diagnostics is not None
        assert turn1.turn_diagnostics.search_diagnostics.run_id == "run-corr-1"
        assert turn1.turn_diagnostics.search_diagnostics.step_number == 1
        assert turn1.turn_diagnostics.search_diagnostics.geocodes[0].provider == "naver"

        settled = _poll_runtime(runtime, turn1)
        assert settled.relaxation_status is RelaxationStatus.READY
        assert observed_threads and observed_threads[0].startswith("optihome-relax")
        assert settled.pending_relaxation is not None
        assert settled.pending_relaxation.run_id == "run-corr-1"
        assert settled.pending_relaxation.step_number == 1
        assert len(settled.pending_relaxation.classifier_calls) == 1
        assert settled.pending_relaxation.classifier_calls[0].choices["relaxation_action"].probabilities == {
            "expand_commute": 0.88,
            "broaden_deals": 0.12,
        }
        assert settled.pending_relaxation.result.diagnostics is not None
        assert settled.pending_relaxation.result.diagnostics.run_id == "run-corr-1"
        assert settled.pending_relaxation.result.diagnostics.step_number == 1

        # Candidate neighborhood assessment records cache miss then hit with run correlation
        assert settled.last_result is not None
        selected_state = runtime.select_candidate(settled, candidate_key(settled.last_result.candidates[0]))
        assessed1 = runtime.assess_neighborhood(selected_state)
        assert assessed1.assessment_diagnostics is not None
        assert assessed1.assessment_diagnostics.cache_hit is False
        assert assessed1.assessment_diagnostics.run_id == "run-corr-1"
        assert assessed1.assessment_diagnostics.step_number == 2

        reopened = runtime.select_candidate(runtime.select_candidate(assessed1, None), candidate_key(settled.last_result.candidates[0]))
        assessed2 = runtime.assess_neighborhood(reopened)
        assert assessed2.assessment_diagnostics is not None
        assert assessed2.assessment_diagnostics.cache_hit is True

        # Canonical serialization of turn & assessment diagnostics never leaks raw coordinates
        encoded_turn = canonical_json(turn1.turn_diagnostics)
        assert "coordinates" not in encoded_turn
        assert json.loads(encoded_turn)["search_diagnostics"]["filter_funnel"]["raw_record_count"] == 1
        assert settled.pending_relaxation.result.diagnostics.filter_funnel.raw_record_count == 6
        assert settled.pending_relaxation.result.diagnostics.filter_funnel.excluded_precision_none == 1
        encoded_assess = serialize_domain(assessed1.assessment_diagnostics)
        assert encoded_assess["run_id"] == "run-corr-1"


def test_poll_relaxation_llm_error_and_relaxation_reply_geocode_error_preserve_diagnostics(
    tmp_path: Path,
) -> None:
    class _RelaxStubLLM:
        def __init__(self, *, fail_summary: bool) -> None:
            self._fail_summary = fail_summary

        def parse_constraints(self, *_args: Any, **_kw: Any) -> ConstraintUpdate:
            return ConstraintUpdate(
                commute_constraints=(
                    CommuteConstraint(label="Work", destination_query="Gangnam", max_travel_minutes=15),
                )
            )

        def parse_relaxation_reply(self, *_args: Any, **_kw: Any) -> RelaxationFeedback:
            return RelaxationFeedback(
                constraint_update=ConstraintUpdate(
                    commute_constraints=(
                        CommuteConstraint(label="Work", destination_query="missing place", max_travel_minutes=20),
                    )
                )
            )

        def generate_prompt(self, *, relaxation: Any = None, **_kw: Any) -> str:
            if relaxation is not None and self._fail_summary:
                raise LLMError("Summary generation failed")
            return "Sparse results"

    class _Geo:
        def geocode(self, query: str) -> GeocodedLocation | None:
            if "missing" in query:
                return None
            return GeocodedLocation(query=query, lat=37.5, lon=127.03)

    class _Iso:
        def get_isochrone(self, **_kw: Any) -> dict[str, Any]:
            return {
                "type": "Polygon",
                "coordinates": [[[127.0, 37.49], [127.06, 37.49], [127.06, 37.52], [127.0, 37.52], [127.0, 37.49]]],
            }

    class _Repo:
        def __init__(self) -> None:
            self._count = 1

        def query_transactions_in_area(self, *_args: Any, **_kw: Any) -> list[Transaction]:
            out = [_sample_tx(i) for i in range(1, self._count + 1)]
            self._count = 4
            return out

    class _Classifier:
        def choose_next_topic(self, **_kw: Any) -> QuestionTopic:
            return QuestionTopic.BUDGET

        def choose_relaxation(self, **_kw: Any) -> RelaxationDecision:
            return RelaxationDecision(action=RelaxationAction.EXPAND_COMMUTE, mode=RelaxationMode.PROPOSE)

    # 1. poll_relaxation LLMError preserves ErrorDiagnostics with originating run_id/step_number
    with OptiHomeRuntime(
        cache_path=tmp_path / "poll_err.sqlite",
        geocoder=_Geo(),
        isochrone_provider=_Iso(),
        housing_repo=_Repo(),
        llm=_RelaxStubLLM(fail_summary=True),
        classifier=_Classifier(),
    ) as rt_poll:
        s0 = rt_poll.initial_state(run_id="run-poll-err")
        s1 = rt_poll.handle_reply(s0, "Gangnam 15m")
        settled = _poll_runtime(rt_poll, s1)
        assert settled.relaxation_status is RelaxationStatus.FAILED
        assert settled.relaxation_error_diagnostics is not None
        assert settled.relaxation_error_diagnostics.error_type == "LLMError"
        assert settled.relaxation_error_diagnostics.run_id == "run-poll-err"
        assert settled.relaxation_error_diagnostics.step_number == 1
        assert "Summary generation failed" in settled.relaxation_error_diagnostics.traceback

        # 2. _handle_relaxation_reply DestinationNotFoundError preserves ErrorDiagnostics
        geo_err = rt_poll.handle_reply(settled, "Try missing place")
        assert geo_err.error_message is not None
        assert geo_err.error_diagnostics is not None
        assert geo_err.error_diagnostics.error_type == "DestinationNotFoundError"
        assert geo_err.error_diagnostics.run_id == "run-poll-err"
        assert geo_err.error_diagnostics.step_number == 2


def test_error_handlers_preserve_exception_types_and_tracebacks_across_seams(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from streamlit.testing.v1 import AppTest

    APP_PATH = Path(__file__).resolve().parents[1] / "src" / "optihome" / "app" / "main.py"

    # 1. Background relaxation error preserves exception type + traceback + originating run/step
    class _FailingClassifier:
        def choose_next_topic(self, **_kw: Any) -> QuestionTopic:
            return QuestionTopic.BUDGET

        def choose_relaxation(self, **_kw: Any) -> RelaxationDecision:
            raise ClassificationError("Jev circuit open")

    class _OneCandRepo:
        def query_transactions_in_area(self, *_args: Any, **_kw: Any) -> list[Transaction]:
            return [_sample_tx(1)]

    class _OneGeo:
        def geocode(self, query: str) -> GeocodedLocation | None:
            if "missing" in query:
                return None
            return GeocodedLocation(query=query, lat=37.5, lon=127.03)

    class _OneIso:
        def get_isochrone(self, **_kw: Any) -> dict[str, Any]:
            return {
                "type": "Polygon",
                "coordinates": [[[127.0, 37.49], [127.06, 37.49], [127.06, 37.52], [127.0, 37.52], [127.0, 37.49]]],
            }

    class _StubReplyLLM:
        def __init__(self, *, parse_error: Exception | None = None, prompt_error: Exception | None = None) -> None:
            self._parse_error = parse_error
            self._prompt_error = prompt_error

        def parse_constraints(self, *_args: Any, **_kw: Any) -> Any:
            if self._parse_error is not None:
                raise self._parse_error
            return ConstraintUpdate(
                commute_constraints=(
                    CommuteConstraint(label="Work", destination_query="Gangnam", max_travel_minutes=15),
                )
            )

        def parse_relaxation_reply(self, *_args: Any, **_kw: Any) -> Any:
            raise AssertionError("not expected")

        def generate_prompt(self, **_kw: Any) -> str:
            if self._prompt_error is not None:
                raise self._prompt_error
            return "Sparse results"

    with OptiHomeRuntime(
        cache_path=tmp_path / "bg_err.sqlite",
        geocoder=_OneGeo(),
        isochrone_provider=_OneIso(),
        housing_repo=_OneCandRepo(),
        llm=_StubReplyLLM(),
        classifier=_FailingClassifier(),
        neighborhood_assessor=SimpleNamespace(
            assess=lambda *_a, **_kw: (_ for _ in ()).throw(
                NeighborhoodAssessmentError("Assessor outage")
            )
        ),
    ) as runtime:
        s0 = runtime.initial_state(run_id="run-err-1")
        s1 = runtime.handle_reply(s0, "Gangnam 15m")
        settled = _poll_runtime(runtime, s1)
        assert settled.relaxation_status is RelaxationStatus.FAILED
        assert settled.relaxation_error_diagnostics is not None
        assert settled.relaxation_error_diagnostics.error_type == "ClassificationError"
        assert settled.relaxation_error_diagnostics.run_id == "run-err-1"
        assert settled.relaxation_error_diagnostics.step_number == 1
        assert "Jev circuit open" in settled.relaxation_error_diagnostics.traceback

        # Neighborhood assessment failure preserves ErrorDiagnostics while keeping UI state equal
        assert settled.last_result is not None
        selected = runtime.select_candidate(settled, candidate_key(settled.last_result.candidates[0]))
        failed_assess = runtime.assess_neighborhood(selected)
        assert failed_assess.neighborhood_assessment.status is NeighborhoodAssessmentStatus.FAILED
        assert failed_assess.error_diagnostics is not None
        assert failed_assess.error_diagnostics.error_type == "NeighborhoodAssessmentError"
        assert failed_assess.error_diagnostics.run_id == "run-err-1"
        assert "Assessor outage" in failed_assess.error_diagnostics.traceback

    # 2. DestinationNotFoundError inside WizardController preserves ErrorDiagnostics
    with OptiHomeRuntime(
        cache_path=tmp_path / "geo_err.sqlite",
        geocoder=_OneGeo(),
        isochrone_provider=_OneIso(),
        housing_repo=_OneCandRepo(),
        llm=SimpleNamespace(
            parse_constraints=lambda *_a, **_kw: ConstraintUpdate(
                commute_constraints=(
                    CommuteConstraint(label="Work", destination_query="missing place", max_travel_minutes=15),
                )
            ),
            parse_relaxation_reply=lambda *_a, **_kw: None,
            generate_prompt=lambda **_kw: "prompt",
        ),
        classifier=_FailingClassifier(),
    ) as rt_geo:
        geo_err_state = rt_geo.handle_reply(rt_geo.initial_state(run_id="run-geo-err"), "missing place 15m")
        assert geo_err_state.error_message is not None
        assert geo_err_state.error_diagnostics is not None
        assert geo_err_state.error_diagnostics.error_type == "DestinationNotFoundError"
        assert geo_err_state.error_diagnostics.run_id == "run-geo-err"
        assert geo_err_state.error_diagnostics.step_number == 1

    # 3. Streamlit UI reply handler preserves full LLMError diagnostics before formatting UI error
    monkeypatch.setattr("optihome.ui.map.st_folium", lambda *_args, **_kwargs: {})
    with OptiHomeRuntime(
        cache_path=tmp_path / "ui_err.sqlite",
        geocoder=_OneGeo(),
        isochrone_provider=_OneIso(),
        housing_repo=_OneCandRepo(),
        llm=_StubReplyLLM(parse_error=LLMError("Gemini HTTP 503")),
        classifier=_FailingClassifier(),
    ) as rt_ui:
        at = AppTest.from_file(str(APP_PATH))
        at.session_state["runtime"] = rt_ui
        at.run(timeout=15)
        initial_run_id = at.session_state["wizard_state"].run_id
        at.text_area[0].input("Work at Gangnam")
        at.button[0].click().run(timeout=15)

        assert not at.exception
        err_state = at.session_state["wizard_state"]
        assert err_state.error_message == "Could not process reply: Gemini HTTP 503"
        assert err_state.error_diagnostics is not None
        assert err_state.error_diagnostics.error_type == "LLMError"
        assert err_state.error_diagnostics.run_id == initial_run_id
        assert err_state.error_diagnostics.step_number == 1
        assert "Gemini HTTP 503" in err_state.error_diagnostics.traceback


def test_background_relaxation_captures_unexpected_errors_classifier_diagnostics_and_cancel_context(
    tmp_path: Path,
) -> None:
    from optihome.app.relaxation import BackgroundRelaxationRunner
    from optihome.domain import ClassifierCallDiagnostics, SearchResult

    class _KeyErrorSearch:
        def search(self, _criteria: SearchCriteria, *, run_context: RunContext | None = None) -> SearchResult:
            raise KeyError("unexpected_column")

    class _OutOfRangeJev:
        def choose_next_topic(self, **_kw: Any) -> QuestionTopic:
            return QuestionTopic.BUDGET

        def choose_relaxation(self, **_kw: Any) -> RelaxationDecision:
            return RelaxationDecision(action=RelaxationAction.EXPAND_COMMUTE, mode=RelaxationMode.PROPOSE)

    class _OkSearch:
        def search(self, criteria: SearchCriteria, *, run_context: RunContext | None = None) -> SearchResult:
            return SearchResult(
                resolved_constraints=(),
                required_intersection_geojson={"type": "Polygon", "coordinates": []},
                candidates=[],
                outcome=SearchOutcome.TOO_FEW,
                total_matching_transactions=0,
            )

    criteria = SearchCriteria(
        commute_constraints=(
            CommuteConstraint(label="Work", destination_query="Gangnam", max_travel_minutes=15),
        ),
        budget=Budget(),
    )
    initial_result = _OkSearch().search(criteria)

    # 1. Unexpected KeyError in worker thread is caught and converted to ErrorDiagnostics with run context
    runner_err = BackgroundRelaxationRunner(
        search_service=_KeyErrorSearch(),
        classifier=_OutOfRangeJev(),
        max_workers=1,
    )
    try:
        job_id = runner_err.start(
            criteria=criteria,
            original_result=initial_result,
            run_context=RunContext(run_id="run-bg-unexpected", step_number=3),
        )
        assert job_id is not None
        deadline = time.monotonic() + 3.0
        job_res = runner_err.poll(job_id)
        while job_res is None and time.monotonic() < deadline:
            time.sleep(0.01)
            job_res = runner_err.poll(job_id)
        assert job_res is not None
        assert job_res.error == "'unexpected_column'"
        assert job_res.run_id == "run-bg-unexpected"
        assert job_res.step_number == 3
        assert job_res.error_diagnostics is not None
        assert job_res.error_diagnostics.error_type == "KeyError"
        assert job_res.error_diagnostics.run_id == "run-bg-unexpected"
        assert job_res.error_diagnostics.step_number == 3
        assert "unexpected_column" in job_res.error_diagnostics.traceback
    finally:
        runner_err.shutdown(wait=True)

    # 2. ClassificationError carrying ClassifierCallDiagnostics preserves classifier_calls on failure
    diag_payload = ClassifierCallDiagnostics(
        operation="choose_relaxation",
        model="jev-latest",
        input_summary={"candidate_count": 0},
        choices={
            "relaxation_action": ClassificationChoiceDiagnostics(
                question="relaxation_action",
                choice="broaden_deals",
                confidence=0.9,
                probabilities={"broaden_deals": 0.9},
            )
        },
        duration_ms=12.5,
    )

    class _DiagErrorClassifier:
        def choose_next_topic(self, **_kw: Any) -> QuestionTopic:
            return QuestionTopic.BUDGET

        def choose_relaxation(self, **_kw: Any) -> RelaxationDecision:
            raise ClassificationError("Out of range", diagnostics=diag_payload)

    runner_cls_err = BackgroundRelaxationRunner(
        search_service=_OkSearch(),
        classifier=_DiagErrorClassifier(),
        max_workers=1,
    )
    try:
        job_id = runner_cls_err.start(
            criteria=criteria,
            original_result=initial_result,
            run_context=RunContext(run_id="run-bg-cls-err", step_number=4),
        )
        assert job_id is not None
        deadline = time.monotonic() + 3.0
        job_res = runner_cls_err.poll(job_id)
        while job_res is None and time.monotonic() < deadline:
            time.sleep(0.01)
            job_res = runner_cls_err.poll(job_id)
        assert job_res is not None
        assert job_res.error == "Out of range"
        assert job_res.classifier_calls == (diag_payload,)
        assert job_res.error_diagnostics is not None
        assert job_res.error_diagnostics.error_type == "ClassificationError"
    finally:
        runner_cls_err.shutdown(wait=True)

    # 3. Pre-start future cancellation retains originating run_id and step_number
    from concurrent.futures import Future

    from optihome.app.relaxation import RelaxationJobResult, _RelaxationJob

    cancelled_future: Future[RelaxationJobResult] = Future()
    cancelled_future.cancel()
    cancelled_job = _RelaxationJob(
        job_id=99,
        future=cancelled_future,
        cancel_event=threading.Event(),
        run_context=RunContext(run_id="run-pre-cancel", step_number=7),
    )
    cancelled_res = cancelled_job.result()
    assert cancelled_res.cancelled is True
    assert cancelled_res.run_id == "run-pre-cancel"
    assert cancelled_res.step_number == 7


def test_jev_classifier_preserves_diagnostics_on_sdk_errors_and_ignores_bool_scores() -> None:
    class _ErrorChoiceClient:
        def __init__(self, *, error: Exception | None = None, response: Any = None) -> None:
            self._error = error
            self._response = response

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def system_one(self, *, state: Any, questions: Any, model: str | None = None) -> Any:
            if self._error is not None:
                raise self._error
            return self._response

    criteria = SearchCriteria(commute_constraints=(), budget=Budget())

    # 1. SDK error attaches ClassifierCallDiagnostics with ErrorDiagnostics and input_summary
    ticks = iter([5.0, 5.05, 6.0, 6.03])
    sdk_err_classifier = JevClassifier(
        client_factory=lambda: _ErrorChoiceClient(error=RuntimeError("typesafe 503")),
        clock=lambda: next(ticks),
    )
    with pytest.raises(ClassificationError, match="typesafe 503") as sdk_exc:
        sdk_err_classifier.choose_next_topic_with_diagnostics(
            available_topics=[QuestionTopic.BUDGET],
            criteria=criteria,
            candidate_count=20,
            last_user_text="hello",
        )
    assert sdk_exc.value.diagnostics is not None
    assert sdk_exc.value.diagnostics.operation == "choose_next_topic"
    assert sdk_exc.value.diagnostics.input_summary["candidate_count"] == 20
    assert sdk_exc.value.diagnostics.duration_ms == pytest.approx(50.0)
    assert sdk_exc.value.diagnostics.error is not None
    assert sdk_exc.value.diagnostics.error.error_type == "RuntimeError"
    assert "typesafe 503" in sdk_exc.value.diagnostics.error.traceback

    # 2. Malformed response attaches diagnostics.error too
    bad_resp_classifier = JevClassifier(
        client_factory=lambda: _ErrorChoiceClient(response=SimpleNamespace(choices={})),
        clock=lambda: next(ticks),
    )
    with pytest.raises(ClassificationError, match="unexpected relaxation") as resp_exc:
        bad_resp_classifier.choose_relaxation_with_diagnostics(
            available_actions=[RelaxationAction.EXPAND_COMMUTE],
            criteria=criteria,
            candidate_count=1,
        )
    assert resp_exc.value.diagnostics is not None
    assert resp_exc.value.diagnostics.operation == "choose_relaxation"
    assert resp_exc.value.diagnostics.error is not None
    assert resp_exc.value.diagnostics.error.error_type == "KeyError"

    # 3. Boolean confidence/probability values are ignored instead of coerced to float
    bool_client = _ErrorChoiceClient(
        response=SimpleNamespace(
            choices={
                "next_topic": SimpleNamespace(
                    choice="budget",
                    confidence=True,
                    probabilities={"budget": 0.9, "deal": False},
                )
            }
        )
    )
    bool_res = JevClassifier(client_factory=lambda: bool_client).choose_next_topic_with_diagnostics(
        available_topics=[QuestionTopic.BUDGET, QuestionTopic.DEAL],
        criteria=criteria,
        candidate_count=15,
    )
    assert bool_res.diagnostics.choices["next_topic"].confidence is None
    assert bool_res.diagnostics.choices["next_topic"].probabilities == {"budget": 0.9}


def test_fallback_geocoder_preserves_nested_cache_hit_and_attempted_providers(
    tmp_path: Path,
) -> None:
    loc = GeocodedLocation(query="Gangnam", lat=37.498, lon=127.028, road_address="Gangnam")
    inner_cache = SqliteApiCache(tmp_path / "inner_geo.sqlite")

    class _PrimaryMiss:
        provider_name = "primary_stub"

        def geocode(self, _query: str) -> GeocodedLocation | None:
            return None

    cached_secondary = CachedGeocoder(
        inner=TravelTimeGeocoder(
            client_factory=lambda: SimpleNamespace(
                geocoding=lambda **_kw: {
                    "type": "FeatureCollection",
                    "features": [
                        {
                            "type": "Feature",
                            "geometry": {"type": "Point", "coordinates": [loc.lon, loc.lat]},
                            "properties": {"label": "Gangnam"},
                        }
                    ],
                }
            )
        ),
        cache=inner_cache,
    )
    # Prime secondary cache
    assert cached_secondary.geocode("Gangnam") == loc

    fallback = FallbackGeocoder((_PrimaryMiss(), cached_secondary))
    res = fallback.geocode_with_diagnostics("Gangnam")
    assert res.location == loc
    assert res.diagnostics.provider == "traveltime"
    assert res.diagnostics.provider_role == "fallback"
    assert res.diagnostics.cache_hit is True
    assert res.diagnostics.attempted_providers == ("primary_stub", "traveltime")


def test_cached_assessor_preserves_model_and_blank_summary_preserves_raw_text(
    tmp_path: Path,
) -> None:
    from optihome.adapters._gemini import DEFAULT_GEMINI_MODEL, GeminiError

    cand = Candidate(
        location_id=20,
        housing_type=HousingType.APARTMENT,
        deal=Deal.JEONSE,
        precision=Precision.JIBUN,
        transaction_count=1,
        lat=37.5,
        lon=127.03,
        address="서울특별시 강남구 역삼동 20",
    )
    crit = SearchCriteria(commute_constraints=(), budget=Budget())
    cache = SqliteApiCache(tmp_path / "assess_model.sqlite")

    raw_ok = json.dumps({"summary": "Quiet street.", "highlights": ["Park"], "concerns": ["Hill"]})
    cached_assessor = CachedNeighborhoodAssessor(
        inner=GeminiNeighborhoodAssessor(
            client_factory=lambda: SimpleNamespace(
                models=SimpleNamespace(generate_content=lambda **_kw: SimpleNamespace(text=raw_ok))
            )
        ),
        cache=cache,
    )
    miss_res = cached_assessor.assess_with_diagnostics(cand, criteria=crit)
    assert miss_res.diagnostics.cache_hit is False
    assert miss_res.diagnostics.model == DEFAULT_GEMINI_MODEL

    hit_res = cached_assessor.assess_with_diagnostics(cand, criteria=crit)
    assert hit_res.diagnostics.cache_hit is True
    assert hit_res.diagnostics.model == DEFAULT_GEMINI_MODEL

    # Blank summary failure preserves GeminiError with raw_text and prompt_payload
    blank_raw = json.dumps({"summary": "   ", "highlights": ["Park"], "concerns": []})
    blank_assessor = GeminiNeighborhoodAssessor(
        client_factory=lambda: SimpleNamespace(
            models=SimpleNamespace(generate_content=lambda **_kw: SimpleNamespace(text=blank_raw))
        )
    )
    with pytest.raises(NeighborhoodAssessmentError, match="empty summary") as exc_info:
        blank_assessor.assess_with_diagnostics(cand, criteria=crit)
    assert isinstance(exc_info.value.__cause__, GeminiError)
    assert exc_info.value.__cause__.raw_text == blank_raw
    assert exc_info.value.__cause__.model == DEFAULT_GEMINI_MODEL
    assert exc_info.value.__cause__.prompt_payload is not None


def test_geojson_bool_coords_ignored_and_select_candidate_clears_failed_assessment_error(
    tmp_path: Path,
) -> None:
    from optihome.app._diagnostics import run_search_with_context
    from optihome.domain import SearchResult

    # 1. Boolean coordinate entries are ignored by summarize_geojson
    mixed_poly: dict[str, Any] = {
        "type": "Polygon",
        "coordinates": [[[True, False], [127.1, 37.5], [127.2, 37.6]]],
    }
    summary = summarize_geojson(mixed_poly)
    assert summary == GeoJsonSummary(
        geometry_type="Polygon",
        polygon_count=1,
        ring_count=1,
        vertex_count=2,
        bbox=(127.1, 37.5, 127.2, 37.6),
    )

    # 2. run_search_with_context dispatches via DiagnosticSearchRunner protocol (no reflection)
    seen_contexts: list[RunContext | None] = []

    class _DiagnosticSearchStub:
        def search(self, _criteria: SearchCriteria) -> SearchResult:
            raise AssertionError("search_with_context must be preferred")

        def search_with_context(
            self,
            _criteria: SearchCriteria,
            *,
            run_context: RunContext | None = None,
        ) -> SearchResult:
            seen_contexts.append(run_context)
            return SearchResult(
                resolved_constraints=(),
                required_intersection_geojson=None,
                candidates=[],
                outcome=SearchOutcome.TOO_FEW,
                total_matching_transactions=0,
            )

    ctx = RunContext(run_id="run-proto", step_number=2)
    run_search_with_context(
        _DiagnosticSearchStub(),
        SearchCriteria(commute_constraints=(), budget=Budget()),
        run_context=ctx,
    )
    assert seen_contexts == [ctx]

    # 3. Clearing/switching candidate after failed assessment clears stale error_diagnostics
    class _FailAssess:
        def assess(self, *_args: Any, **_kw: Any) -> NeighborhoodAssessment | None:
            raise NeighborhoodAssessmentError("Assessor down")

    class _StubGeo:
        def geocode(self, q: str) -> GeocodedLocation | None:
            return GeocodedLocation(query=q, lat=37.5, lon=127.03)

    class _StubIso:
        def get_isochrone(self, **_kw: Any) -> dict[str, Any]:
            return {
                "type": "Polygon",
                "coordinates": [[[127.0, 37.49], [127.06, 37.49], [127.06, 37.52], [127.0, 37.49]]],
            }

    class _TwoCandRepo:
        def query_transactions_in_area(self, *_a: Any, **_kw: Any) -> list[Transaction]:
            return [_sample_tx(1), _sample_tx(2)]

    class _StubLLM:
        def parse_constraints(self, *_a: Any, **_kw: Any) -> ConstraintUpdate:
            return ConstraintUpdate(
                commute_constraints=(
                    CommuteConstraint(label="Work", destination_query="Gangnam", max_travel_minutes=20),
                )
            )

        def parse_relaxation_reply(self, *_a: Any, **_kw: Any) -> RelaxationFeedback:
            return RelaxationFeedback()

        def generate_prompt(self, **_kw: Any) -> str:
            return "Sparse"

    class _StubCls:
        def choose_next_topic(self, **_kw: Any) -> QuestionTopic:
            return QuestionTopic.BUDGET

        def choose_relaxation(self, **_kw: Any) -> RelaxationDecision:
            return RelaxationDecision(action=RelaxationAction.EXPAND_COMMUTE, mode=RelaxationMode.PROPOSE)

    with OptiHomeRuntime(
        cache_path=tmp_path / "clear_err.sqlite",
        geocoder=_StubGeo(),
        isochrone_provider=_StubIso(),
        housing_repo=_TwoCandRepo(),
        llm=_StubLLM(),
        classifier=_StubCls(),
        neighborhood_assessor=_FailAssess(),
    ) as runtime:
        s = runtime.handle_reply(runtime.initial_state(run_id="run-clear"), "Gangnam 20m")
        assert s.last_result is not None
        key1 = candidate_key(s.last_result.candidates[0])
        key2 = candidate_key(s.last_result.candidates[1])
        failed = runtime.assess_neighborhood(runtime.select_candidate(s, key1))
        assert failed.error_diagnostics is not None

        switched = runtime.select_candidate(failed, key2)
        assert switched.error_diagnostics is None

        failed_again = runtime.assess_neighborhood(switched)
        assert failed_again.error_diagnostics is not None
        cleared = runtime.select_candidate(failed_again, None)
        assert cleared.error_diagnostics is None


def test_review_fixes_enum_types_nonfinite_jev_scores_and_preserved_failure_diagnostics(
    tmp_path: Path,
) -> None:
    from optihome.app._diagnostics import call_llm_parse_constraints
    from optihome.domain import RelaxationDiagnostics

    # 1. Non-diagnostic LLM fallback uses neutral port operation and prompt_payload=None
    class _MinimalLLM:
        def parse_constraints(self, *_a: Any, **_kw: Any) -> ConstraintUpdate:
            return ConstraintUpdate()

        def parse_relaxation_reply(self, *_a: Any, **_kw: Any) -> RelaxationFeedback:
            return RelaxationFeedback()

        def generate_prompt(self, **_kw: Any) -> str:
            return "Prompt"

    llm_fb = call_llm_parse_constraints(
        _MinimalLLM(),
        "hello",
        current_criteria=SearchCriteria(commute_constraints=(), budget=Budget()),
        current_topic=QuestionTopic.COMMUTE,
    )
    assert llm_fb.diagnostics.operation == "parse_constraints"
    assert llm_fb.diagnostics.prompt_payload is None

    # 2. JevClassifier ignores non-finite confidence/probabilities and populates formatted error on out-of-range
    class _NonFiniteChoiceClient:
        def __init__(self, choice: str) -> None:
            self._choice = choice

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def system_one(self, **_kwargs: Any) -> Any:
            return SimpleNamespace(
                choices={
                    "next_topic": SimpleNamespace(
                        choice=self._choice,
                        confidence=float("nan"),
                        probabilities={"budget": 0.8, "deal": float("inf"), "floor_space": float("nan")},
                    )
                }
            )

    crit = SearchCriteria(commute_constraints=(), budget=Budget())
    nf_res = JevClassifier(
        client_factory=lambda: _NonFiniteChoiceClient("budget")
    ).choose_next_topic_with_diagnostics(
        available_topics=[QuestionTopic.BUDGET, QuestionTopic.DEAL],
        criteria=crit,
        candidate_count=12,
    )
    assert nf_res.diagnostics.choices["next_topic"].confidence is None
    assert nf_res.diagnostics.choices["next_topic"].probabilities == {"budget": 0.8}
    assert canonical_json(nf_res.diagnostics)

    with pytest.raises(ClassificationError) as oor_err:
        JevClassifier(
            client_factory=lambda: _NonFiniteChoiceClient("floor_space")
        ).choose_next_topic_with_diagnostics(
            available_topics=[QuestionTopic.BUDGET],
            criteria=crit,
            candidate_count=12,
        )
    assert oor_err.value.diagnostics is not None
    assert oor_err.value.diagnostics.error is not None
    assert "ClassificationError" in oor_err.value.diagnostics.error.traceback

    # 3. Runtime submit_reply preserves GeminiError raw_text & prompt_payload on failed LLM turn
    bad_llm = GeminiLLMClient(
        client_factory=lambda: SimpleNamespace(
            models=SimpleNamespace(generate_content=lambda **_kw: SimpleNamespace(text="{bad-json"))
        )
    )
    bad_assessor = GeminiNeighborhoodAssessor(
        client_factory=lambda: SimpleNamespace(
            models=SimpleNamespace(generate_content=lambda **_kw: SimpleNamespace(text="{bad-assess"))
        )
    )
    with OptiHomeRuntime(
        cache_path=tmp_path / "fail_payloads.sqlite",
        geocoder=_SimpleStubGeocoder({"Gangnam": GeocodedLocation(query="Gangnam", lat=37.5, lon=127.03)}),
        isochrone_provider=_SimpleStubIsochrone(
            {(37.5, 127.03): {"type": "Polygon", "coordinates": [[[127.0, 37.49], [127.06, 37.49], [127.06, 37.52], [127.0, 37.49]]]}}
        ),
        housing_repo=SimpleNamespace(query_transactions_in_area=lambda *_a, **_kw: [_sample_tx(1)]),
        llm=bad_llm,
        classifier=JevClassifier(client_factory=lambda: _NonFiniteChoiceClient("budget")),
        neighborhood_assessor=bad_assessor,
    ) as rt_err:
        err_state = rt_err.submit_reply(rt_err.initial_state(run_id="run-fail-raw"), "Gangnam 20m")
        assert err_state.error_diagnostics is not None
        assert err_state.turn_diagnostics is not None
        assert len(err_state.turn_diagnostics.llm_calls) == 1
        assert err_state.turn_diagnostics.llm_calls[0].raw_text == "{bad-json"
        assert err_state.turn_diagnostics.llm_calls[0].prompt_payload is not None
        assert err_state.turn_diagnostics.llm_calls[0].error is not None

        # 4. Runtime assess_neighborhood preserves GeminiError raw_text & model on AssessmentDiagnostics
        fake_res_state = WizardState(
            criteria=crit,
            answered_topics=frozenset(),
            current_topic=None,
            current_prompt="",
            step_number=2,
            last_result=rt_err.search_service.search(
                SearchCriteria(
                    commute_constraints=(
                        CommuteConstraint(label="W", destination_query="Gangnam", max_travel_minutes=20),
                    ),
                    budget=Budget(),
                )
            ),
            resolved_outcome=SearchOutcome.TOO_FEW,
            run_id="run-fail-raw",
        )
        sel = rt_err.select_candidate(
            fake_res_state,
            candidate_key(fake_res_state.last_result.candidates[0]),  # type: ignore[union-attr]
        )
        failed_assess = rt_err.assess_neighborhood(sel)
        assert failed_assess.assessment_diagnostics is not None
        assert failed_assess.assessment_diagnostics.outcome is NeighborhoodAssessmentStatus.FAILED
        assert failed_assess.assessment_diagnostics.raw_text == "{bad-assess"
        assert failed_assess.assessment_diagnostics.model is not None
        assert failed_assess.assessment_diagnostics.error is not None

    # 5. poll_relaxation preserves RelaxationDiagnostics across READY, worker FAILED, and prompt LLMError
    prompt_calls = 0

    class _PollDiagLLM:
        def parse_constraints(self, *_a: Any, **_kw: Any) -> ConstraintUpdate:
            return ConstraintUpdate(
                commute_constraints=(
                    CommuteConstraint(label="Work", destination_query="Gangnam", max_travel_minutes=15),
                )
            )

        def parse_relaxation_reply(self, *_a: Any, **_kw: Any) -> RelaxationFeedback:
            return RelaxationFeedback()

        def generate_prompt(self, *, relaxation: Any = None, **_kw: Any) -> str:
            nonlocal prompt_calls
            prompt_calls += 1
            if relaxation is not None and prompt_calls > 2:
                raise LLMError("Summary failed")
            return "Sparse" if relaxation is None else "Relaxed"

    class _TwoStepRepo:
        def __init__(self) -> None:
            self._n = 0

        def query_transactions_in_area(self, *_a: Any, **_kw: Any) -> list[Transaction]:
            self._n += 1
            return [_sample_tx(i) for i in range(1, 2 if self._n in (1, 3) else 5)]

    class _RelaxChoiceClient:
        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_a: object) -> None:
            return None

        def system_one(self, **_kw: Any) -> Any:
            return SimpleNamespace(
                choices={
                    "relaxation_action": SimpleNamespace(
                        choice="expand_commute",
                        confidence=0.9,
                        probabilities={"expand_commute": 0.9},
                    ),
                    "relaxation_mode": SimpleNamespace(
                        choice="propose",
                        confidence=0.8,
                        probabilities={"propose": 0.8},
                    ),
                }
            )

    with OptiHomeRuntime(
        cache_path=tmp_path / "poll_diag.sqlite",
        geocoder=_SimpleStubGeocoder({"Gangnam": GeocodedLocation(query="Gangnam", lat=37.5, lon=127.03)}),
        isochrone_provider=_SimpleStubIsochrone(
            {(37.5, 127.03): {"type": "Polygon", "coordinates": [[[127.0, 37.49], [127.06, 37.49], [127.06, 37.52], [127.0, 37.49]]]}}
        ),
        housing_repo=_TwoStepRepo(),
        llm=_PollDiagLLM(),
        classifier=JevClassifier(client_factory=_RelaxChoiceClient),
    ) as rt_poll_diag:
        s_init = rt_poll_diag.initial_state(run_id="run-poll-diag")
        s_turn = rt_poll_diag.handle_reply(s_init, "Gangnam 15m")
        s_ready = _poll_runtime(rt_poll_diag, s_turn)
        assert s_ready.relaxation_status is RelaxationStatus.READY
        assert isinstance(s_ready.relaxation_diagnostics, RelaxationDiagnostics)
        assert s_ready.relaxation_diagnostics.run_id == "run-poll-diag"
        assert s_ready.relaxation_diagnostics.step_number == 1
        assert len(s_ready.relaxation_diagnostics.classifier_calls) == 1
        assert s_ready.relaxation_diagnostics.prompt_call is not None
        assert s_ready.relaxation_diagnostics.prompt_call.parsed_output == "Relaxed"
        assert s_ready.relaxation_diagnostics.search_diagnostics is not None
        assert s_ready.relaxation_diagnostics.search_diagnostics.outcome is SearchOutcome.TARGET_REACHED
        assert s_ready.relaxation_diagnostics.search_diagnostics.isochrones[0].transport_mode is TransportMode.PUBLIC_TRANSPORT
        assert "coordinates" not in canonical_json(s_ready.relaxation_diagnostics)

        # Prompt error during poll_relaxation preserves classifier_calls and failed prompt_call
        s_turn2 = rt_poll_diag.handle_reply(s_init, "Gangnam 15m")
        s_prompt_err = _poll_runtime(rt_poll_diag, s_turn2)
        assert s_prompt_err.relaxation_status is RelaxationStatus.FAILED
        assert s_prompt_err.relaxation_diagnostics is not None
        assert len(s_prompt_err.relaxation_diagnostics.classifier_calls) == 1
        assert s_prompt_err.relaxation_diagnostics.prompt_call is not None
        assert s_prompt_err.relaxation_diagnostics.prompt_call.error is not None






