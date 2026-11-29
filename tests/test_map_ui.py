"""Tests for the thin map rendering UI boundary (optihome.ui.map)."""

from __future__ import annotations

import folium
from folium.plugins import MarkerCluster

from optihome.domain import Candidate, Deal, GeocodedLocation, HousingType, Precision
from optihome.ui.map import DEFAULT_CENTER, DEFAULT_ZOOM, MapConfig, build_map


def _candidate(idx: int) -> Candidate:
    return Candidate(
        location_id=idx,
        housing_type=HousingType.APARTMENT,
        deal=Deal.JEONSE,
        precision=Precision.JIBUN,
        transaction_count=2,
        lat=37.50 + idx * 0.0005,
        lon=127.03 + idx * 0.0005,
        address=f"서울특별시 강남구 역삼동 {idx}",
        building_name=f"테스트아파트 {idx}",
        latest_amount_manwon=35_000,
        latest_monthly_rent_manwon=0,
        latest_floor_space=59.9,
        latest_contract_date="2026-10-15",
    )


def test_build_map_returns_folium_map_with_default_viewport() -> None:
    fmap = build_map()

    assert isinstance(fmap, folium.Map)
    assert tuple(fmap.location) == DEFAULT_CENTER
    assert fmap.options["zoom"] == DEFAULT_ZOOM


def test_build_map_applies_custom_config() -> None:
    config = MapConfig(center=(37.5519, 127.0738), zoom=14)

    fmap = build_map(config)

    assert isinstance(fmap, folium.Map)
    assert tuple(fmap.location) == (37.5519, 127.0738)
    assert fmap.options["zoom"] == 14


def test_build_map_overlays_isochrone_destination_and_sparse_candidates() -> None:
    iso = {
        "type": "Polygon",
        "coordinates": [[[127.0, 37.49], [127.06, 37.49], [127.06, 37.52], [127.0, 37.49]]],
    }
    dest = GeocodedLocation(
        query="테헤란로 152",
        lat=37.5000263,
        lon=127.0365456,
        road_address="서울특별시 강남구 테헤란로 152",
    )
    candidates = [_candidate(1), _candidate(2)]  # tooFew count — still rendered!

    fmap = build_map(
        isochrone_geojson=iso,
        destination=dest,
        candidates=candidates,
        cluster_threshold=30,
    )

    children = list(fmap._children.values())
    geojson_layers = [c for c in children if isinstance(c, folium.GeoJson)]
    markers = [c for c in children if isinstance(c, folium.Marker)]
    clusters = [c for c in children if isinstance(c, MarkerCluster)]

    assert len(geojson_layers) == 1
    assert len(clusters) == 0
    # 1 destination marker + 2 candidate markers
    assert len(markers) == 3
    assert tuple(fmap.location) == (dest.lat, dest.lon)


def test_build_map_clusters_dense_candidates_and_renders_all() -> None:
    candidates = [_candidate(i) for i in range(1, 36)]  # tooMany count — all clustered & rendered

    fmap = build_map(candidates=candidates, cluster_threshold=30)

    children = list(fmap._children.values())
    clusters = [c for c in children if isinstance(c, MarkerCluster)]
    assert len(clusters) == 1
    cluster_markers = [
        c for c in clusters[0]._children.values() if isinstance(c, folium.Marker)
    ]
    assert len(cluster_markers) == 35
