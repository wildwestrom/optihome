"""Tests for the thin map rendering UI boundary (optihome.ui.map)."""

from __future__ import annotations

from typing import Any

import folium
import pytest
from folium.plugins import MarkerCluster

from optihome.domain import (
    Candidate,
    CommuteConstraint,
    Deal,
    GeocodedLocation,
    HousingType,
    Precision,
    Priority,
    ResolvedCommuteConstraint,
    candidate_key,
)
from optihome.ui.map import (
    DEFAULT_CENTER,
    DEFAULT_MAX_MAP_MARKERS,
    DEFAULT_ZOOM,
    PREFERRED_OVERLAP_LAYER_NAME,
    REQUIRED_INTERSECTION_LAYER_NAME,
    SELECTED_CANDIDATE_ZOOM,
    MapConfig,
    build_map,
    candidate_marker_tooltip,
    resolve_clicked_candidate,
    select_map_candidates,
)


def _rect(min_lon: float, min_lat: float, max_lon: float, max_lat: float) -> dict[str, Any]:
    return {
        "type": "Polygon",
        "coordinates": [
            [
                [min_lon, min_lat],
                [max_lon, min_lat],
                [max_lon, max_lat],
                [min_lon, max_lat],
                [min_lon, min_lat],
            ]
        ],
    }


def _candidate(idx: int, *, matched_preferred: tuple[str, ...] = ()) -> Candidate:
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
        matched_preferred=matched_preferred,
    )


def _resolved(
    label: str,
    *,
    lat: float,
    lon: float,
    priority: Priority,
    iso: dict[str, Any],
) -> ResolvedCommuteConstraint:
    return ResolvedCommuteConstraint(
        constraint=CommuteConstraint(
            label=label,
            destination_query=f"{label} Address",
            max_travel_minutes=30,
            priority=priority,
        ),
        destination=GeocodedLocation(
            query=f"{label} Address",
            lat=lat,
            lon=lon,
            road_address=f"{label} Road",
        ),
        isochrone_geojson=iso,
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


def test_build_map_overlays_individual_isochrones_required_intersection_and_candidates() -> None:
    work = _resolved(
        "Work",
        lat=37.50,
        lon=127.02,
        priority=Priority.REQUIRED,
        iso=_rect(127.00, 37.49, 127.05, 37.53),
    )
    school = _resolved(
        "School",
        lat=37.52,
        lon=127.05,
        priority=Priority.REQUIRED,
        iso=_rect(127.02, 37.50, 127.07, 37.54),
    )
    gym = _resolved(
        "Gym",
        lat=37.51,
        lon=127.03,
        priority=Priority.PREFERRED,
        iso=_rect(127.02, 37.50, 127.04, 37.52),
    )
    intersection = _rect(127.02, 37.50, 127.05, 37.53)
    candidates = [_candidate(1, matched_preferred=("Gym",)), _candidate(2)]

    fmap = build_map(
        resolved_constraints=(work, school, gym),
        required_intersection_geojson=intersection,
        candidates=candidates,
        cluster_threshold=30,
    )

    children = list(fmap._children.values())
    geojson_layers = [c for c in children if isinstance(c, folium.GeoJson)]
    markers = [c for c in children if isinstance(c, folium.Marker)]
    clusters = [c for c in children if isinstance(c, MarkerCluster)]
    layer_controls = [c for c in children if isinstance(c, folium.LayerControl)]

    # 3 individual isochrones + 1 active required intersection
    assert len(geojson_layers) == 4
    layer_names = {layer.layer_name for layer in geojson_layers}
    assert "필수 통근 권역 교집합" in layer_names
    assert any("Work" in name for name in layer_names)
    assert any("School" in name for name in layer_names)
    assert any("Gym" in name for name in layer_names)
    assert len(clusters) == 0
    # 3 destination markers + 2 candidate markers
    assert len(markers) == 5
    assert len(layer_controls) == 1


def test_build_map_renders_individual_isochrones_when_required_intersection_is_empty() -> None:
    west = _resolved(
        "West",
        lat=37.50,
        lon=126.85,
        priority=Priority.REQUIRED,
        iso=_rect(126.80, 37.49, 126.90, 37.52),
    )
    east = _resolved(
        "East",
        lat=37.54,
        lon=127.15,
        priority=Priority.REQUIRED,
        iso=_rect(127.10, 37.52, 127.20, 37.56),
    )

    fmap = build_map(
        resolved_constraints=(west, east),
        required_intersection_geojson=None,
        candidates=(),
    )

    children = list(fmap._children.values())
    geojson_layers = [c for c in children if isinstance(c, folium.GeoJson)]
    markers = [c for c in children if isinstance(c, folium.Marker)]

    assert len(geojson_layers) == 2
    assert all(layer.layer_name != "Required Intersection" for layer in geojson_layers)
    assert len(markers) == 2
    # Viewport centers on mean of destinations: (37.52, 127.00)
    assert tuple(fmap.location) == pytest.approx((37.52, 127.0))


def test_build_map_clusters_dense_candidates_and_renders_all() -> None:
    candidates = [_candidate(i) for i in range(1, 36)]

    fmap = build_map(candidates=candidates, cluster_threshold=30)

    children = list(fmap._children.values())
    clusters = [c for c in children if isinstance(c, MarkerCluster)]
    assert len(clusters) == 1
    cluster_markers = [
        c for c in clusters[0]._children.values() if isinstance(c, folium.Marker)
    ]
    assert len(cluster_markers) == 35


def test_resolve_clicked_candidate_disambiguates_same_location_by_tooltip() -> None:
    jeonse = _candidate(1)
    sale = Candidate(
        location_id=1,
        housing_type=HousingType.APARTMENT,
        deal=Deal.SALE,
        precision=Precision.JIBUN,
        transaction_count=3,
        lat=jeonse.lat,
        lon=jeonse.lon,
        address=jeonse.address,
        building_name=jeonse.building_name,
        latest_amount_manwon=90_000,
    )

    map_state = {
        "last_object_clicked": {"lat": sale.lat, "lng": sale.lon},
        "last_object_clicked_tooltip": candidate_marker_tooltip(sale),
    }

    assert resolve_clicked_candidate(map_state, [jeonse, sale]) == sale


def test_resolve_clicked_candidate_ignores_destination_marker_clicks() -> None:
    cand = _candidate(1)
    map_state = {
        "last_object_clicked": {"lat": cand.lat, "lng": cand.lon},
        "last_object_clicked_tooltip": "[Required] Work (30m): 서울특별시 강남구 테헤란로 152",
    }

    assert resolve_clicked_candidate(map_state, [cand]) is None


def test_resolve_clicked_candidate_matches_by_coordinates_when_tooltip_missing() -> None:
    cand1 = _candidate(1)
    cand2 = _candidate(2)
    map_state = {
        "last_object_clicked": {"lat": cand2.lat, "lng": cand2.lon},
        "last_object_clicked_tooltip": None,
    }

    assert resolve_clicked_candidate(map_state, [cand1, cand2]) == cand2
    assert resolve_clicked_candidate({}, [cand1, cand2]) is None


def test_build_map_highlights_selected_candidate_and_omits_statistical_popup_clutter() -> None:
    cand1 = _candidate(1)
    cand2 = _candidate(2)

    fmap = build_map(
        candidates=[cand1, cand2],
        selected_candidate_key=candidate_key(cand2),
    )

    rendered = fmap.get_root().render()
    assert "Transactions:" not in rendered
    assert "purple" in rendered


def test_select_map_candidates_returns_all_when_within_cap_or_uncapped() -> None:
    candidates = [_candidate(i) for i in range(1, 6)]

    assert select_map_candidates(candidates, max_markers=10) == candidates
    assert select_map_candidates(candidates, max_markers=5) == candidates
    assert select_map_candidates(candidates, max_markers=None) == candidates
    assert select_map_candidates(candidates, max_markers=0) == []

    with pytest.raises(ValueError, match="non-negative"):
        select_map_candidates(candidates, max_markers=-1)


def test_select_map_candidates_caps_and_retains_selected_candidate_beyond_cap() -> None:
    candidates = [_candidate(i) for i in range(1, 11)]

    # Basic cap preserves top ranked order
    assert select_map_candidates(candidates, max_markers=4) == candidates[:4]

    # Selected candidate already within cap leaves list unchanged
    assert (
        select_map_candidates(
            candidates,
            max_markers=4,
            selected_candidate_key=candidate_key(candidates[1]),
        )
        == candidates[:4]
    )

    # Selected candidate ranked beyond cap replaces last slot
    selected = candidates[7]
    capped = select_map_candidates(
        candidates,
        max_markers=4,
        selected_candidate_key=candidate_key(selected),
    )
    assert len(capped) == 4
    assert capped == [*candidates[:3], selected]

    # Unknown selected key does not disturb top-N slice
    unknown = _candidate(999)
    assert (
        select_map_candidates(
            candidates,
            max_markers=4,
            selected_candidate_key=candidate_key(unknown),
        )
        == candidates[:4]
    )


def test_build_map_caps_markers_retains_selected_and_supports_uncapped() -> None:
    candidates = [_candidate(i) for i in range(1, 41)]
    selected = candidates[34]  # ranked #35, beyond max_markers=10

    fmap = build_map(
        candidates=candidates,
        selected_candidate_key=candidate_key(selected),
        max_markers=10,
        cluster_threshold=30,
    )
    children = list(fmap._children.values())
    markers = [c for c in children if isinstance(c, folium.Marker)]
    clusters = [c for c in children if isinstance(c, MarkerCluster)]
    assert len(clusters) == 0
    assert len(markers) == 10
    rendered = fmap.get_root().render()
    assert candidate_marker_tooltip(selected) in rendered
    assert "purple" in rendered

    # Uncapped mode renders all 40 markers inside MarkerCluster
    uncapped = build_map(
        candidates=candidates,
        max_markers=None,
        cluster_threshold=30,
    )
    uncapped_clusters = [c for c in uncapped._children.values() if isinstance(c, MarkerCluster)]
    assert len(uncapped_clusters) == 1
    uncapped_markers = [
        c for c in uncapped_clusters[0]._children.values() if isinstance(c, folium.Marker)
    ]
    assert len(uncapped_markers) == 40

    # Default cap bounds large result sets to DEFAULT_MAX_MAP_MARKERS
    large = [_candidate(i) for i in range(1, DEFAULT_MAX_MAP_MARKERS + 51)]
    default_capped = build_map(candidates=large)
    default_clusters = [
        c for c in default_capped._children.values() if isinstance(c, MarkerCluster)
    ]
    assert len(default_clusters) == 1
    default_markers = [
        c for c in default_clusters[0]._children.values() if isinstance(c, folium.Marker)
    ]
    assert len(default_markers) == DEFAULT_MAX_MAP_MARKERS


def test_build_map_keeps_selected_candidate_unclustered_and_on_top_in_dense_results() -> None:
    candidates = [_candidate(i) for i in range(1, 36)]
    selected = candidates[12]

    fmap = build_map(
        candidates=candidates,
        selected_candidate_key=candidate_key(selected),
        cluster_threshold=30,
    )

    children = list(fmap._children.values())
    clusters = [c for c in children if isinstance(c, MarkerCluster)]
    direct_markers = [c for c in children if isinstance(c, folium.Marker)]

    assert len(clusters) == 1
    cluster_markers = [
        c for c in clusters[0]._children.values() if isinstance(c, folium.Marker)
    ]
    assert len(cluster_markers) == len(candidates) - 1
    assert len(direct_markers) == 1
    assert tuple(direct_markers[0].location) == (selected.lat, selected.lon)
    assert direct_markers[0].options["z_index_offset"] == 1000
    assert "purple" in fmap.get_root().render()


def test_build_map_focuses_default_viewport_on_selected_candidate_and_respects_config_override() -> (
    None
):
    work = _resolved(
        "Work",
        lat=37.55,
        lon=126.95,
        priority=Priority.REQUIRED,
        iso=_rect(126.90, 37.52, 127.00, 37.58),
    )
    intersection = _rect(126.92, 37.53, 126.98, 37.57)
    cand1 = _candidate(1)
    cand2 = _candidate(2)

    focused = build_map(
        resolved_constraints=(work,),
        required_intersection_geojson=intersection,
        candidates=[cand1, cand2],
        selected_candidate_key=candidate_key(cand2),
    )
    assert tuple(focused.location) == pytest.approx((cand2.lat, cand2.lon))
    assert focused.options["zoom"] == SELECTED_CANDIDATE_ZOOM == 15

    explicit = MapConfig(center=(37.56, 127.08), zoom=13)
    overridden = build_map(
        explicit,
        resolved_constraints=(work,),
        required_intersection_geojson=intersection,
        candidates=[cand1, cand2],
        selected_candidate_key=candidate_key(cand2),
    )
    assert tuple(overridden.location) == pytest.approx((37.56, 127.08))
    assert overridden.options["zoom"] == 13

    overview = build_map(
        resolved_constraints=(work,),
        required_intersection_geojson=intersection,
        candidates=[cand1, cand2],
        selected_candidate_key=None,
    )
    assert tuple(overview.location) == pytest.approx((37.55, 126.95))
    assert overview.options["zoom"] == 12


def test_candidate_marker_tooltip_covers_supported_housing_types_without_detached() -> None:
    expected = {
        HousingType.APARTMENT: "아파트",
        HousingType.VILLA: "연립·다세대",
        HousingType.OFFICETEL: "오피스텔",
    }
    assert set(expected.keys()) == set(HousingType)
    for ht, label in expected.items():
        cand = Candidate(
            location_id=1,
            housing_type=ht,
            deal=Deal.JEONSE,
            precision=Precision.JIBUN,
            transaction_count=1,
            lat=37.5,
            lon=127.0,
            address="서울특별시 강남구 역삼동 1",
            building_name="테스트건물",
        )
        tooltip = candidate_marker_tooltip(cand)
        assert label in tooltip
        assert "단독" not in tooltip
        assert "다가구" not in tooltip


def test_build_map_highlights_required_preferred_overlap_with_distinct_style_and_legend() -> None:
    work = _resolved(
        "직장",
        lat=37.50,
        lon=127.02,
        priority=Priority.REQUIRED,
        iso=_rect(127.00, 37.49, 127.06, 37.54),
    )
    gym = _resolved(
        "헬스장",
        lat=37.52,
        lon=127.04,
        priority=Priority.PREFERRED,
        iso=_rect(127.03, 37.51, 127.08, 37.55),
    )
    required_intersection = _rect(127.00, 37.49, 127.06, 37.54)
    preferred_overlap = _rect(127.03, 37.51, 127.06, 37.54)

    fmap = build_map(
        resolved_constraints=(work, gym),
        required_intersection_geojson=required_intersection,
        preferred_overlap_geojson=preferred_overlap,
        candidates=[_candidate(1, matched_preferred=("헬스장",))],
    )

    geojson_layers = [c for c in fmap._children.values() if isinstance(c, folium.GeoJson)]
    layer_names = [layer.layer_name for layer in geojson_layers]
    assert len(geojson_layers) == 4
    assert REQUIRED_INTERSECTION_LAYER_NAME in layer_names
    assert PREFERRED_OVERLAP_LAYER_NAME in layer_names
    # Overlap layer must be added after required intersection so it renders on top
    assert layer_names.index(PREFERRED_OVERLAP_LAYER_NAME) > layer_names.index(
        REQUIRED_INTERSECTION_LAYER_NAME
    )

    req_layer = next(
        layer for layer in geojson_layers if layer.layer_name == REQUIRED_INTERSECTION_LAYER_NAME
    )
    overlap_layer = next(
        layer for layer in geojson_layers if layer.layer_name == PREFERRED_OVERLAP_LAYER_NAME
    )
    req_style = req_layer.style_function({})
    overlap_style = overlap_layer.style_function({})
    assert overlap_style["fillColor"] != req_style["fillColor"]
    assert overlap_style["color"] != req_style["color"]
    assert overlap_style["fillOpacity"] > req_style["fillOpacity"]

    rendered = fmap.get_root().render()
    assert PREFERRED_OVERLAP_LAYER_NAME in rendered
    assert "optihome-map-legend" in rendered


def test_build_map_omits_preferred_overlap_layer_and_legend_entry_when_none() -> None:
    work = _resolved(
        "직장",
        lat=37.50,
        lon=127.02,
        priority=Priority.REQUIRED,
        iso=_rect(127.00, 37.49, 127.06, 37.54),
    )
    far_pref = _resolved(
        "해변",
        lat=35.10,
        lon=129.00,
        priority=Priority.PREFERRED,
        iso=_rect(128.90, 35.00, 129.10, 35.20),
    )

    fmap = build_map(
        resolved_constraints=(work, far_pref),
        required_intersection_geojson=_rect(127.00, 37.49, 127.06, 37.54),
        preferred_overlap_geojson=None,
    )

    geojson_layers = [c for c in fmap._children.values() if isinstance(c, folium.GeoJson)]
    layer_names = {layer.layer_name for layer in geojson_layers}
    assert PREFERRED_OVERLAP_LAYER_NAME not in layer_names
    assert PREFERRED_OVERLAP_LAYER_NAME not in fmap.get_root().render()
