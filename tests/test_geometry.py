"""Tests for shapely isochrone intersection and preferred-constraint ranking."""

from __future__ import annotations

from typing import Any

import pytest
from shapely.geometry import Point, shape

from optihome.adapters.geometry import (
    geojson_centroid,
    intersect_isochrones,
    intersect_required_with_preferred,
    rank_candidates_by_preferred,
)
from optihome.domain import (
    Candidate,
    CommuteConstraint,
    Deal,
    GeocodedLocation,
    GeoPoint,
    HousingType,
    Precision,
    Priority,
    ResolvedCommuteConstraint,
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


def _candidate(location_id: int, *, lon: float, lat: float) -> Candidate:
    return Candidate(
        location_id=location_id,
        housing_type=HousingType.APARTMENT,
        deal=Deal.JEONSE,
        precision=Precision.JIBUN,
        transaction_count=1,
        lat=lat,
        lon=lon,
    )


def _resolved(
    label: str,
    iso: dict[str, Any],
    *,
    priority: Priority = Priority.PREFERRED,
) -> ResolvedCommuteConstraint:
    return ResolvedCommuteConstraint(
        constraint=CommuteConstraint(
            label=label,
            destination_query=label,
            max_travel_minutes=20,
            priority=priority,
        ),
        destination=GeocodedLocation(query=label, lat=37.5, lon=127.0),
        isochrone_geojson=iso,
    )


def test_intersect_isochrones_computes_overlap_of_multiple_required_polygons() -> None:
    poly_a = _rect(127.00, 37.50, 127.06, 37.56)
    poly_b = _rect(127.03, 37.52, 127.09, 37.58)
    poly_c = _rect(127.02, 37.51, 127.05, 37.55)

    result = intersect_isochrones([poly_a, poly_b, poly_c])

    assert result is not None
    assert result["type"] in {"Polygon", "MultiPolygon"}
    geom = shape(result)
    # Expected overlap: lon [127.03, 127.05], lat [37.52, 37.55]
    assert geom.bounds == (127.03, 37.52, 127.05, 37.55)
    assert geom.contains(Point(127.04, 37.53))
    assert not geom.contains(Point(127.01, 37.53))  # only in A
    assert not geom.contains(Point(127.08, 37.57))  # only in B


def test_intersect_isochrones_returns_none_when_disjoint() -> None:
    west = _rect(126.80, 37.50, 126.90, 37.55)
    east = _rect(127.10, 37.50, 127.20, 37.55)

    assert intersect_isochrones([west, east]) is None


def test_intersect_isochrones_returns_none_when_polygons_only_touch_at_edge_or_point() -> None:
    left = _rect(127.00, 37.50, 127.05, 37.55)
    right_touching_edge = _rect(127.05, 37.50, 127.10, 37.55)
    corner_touching = _rect(127.05, 37.55, 127.10, 37.60)

    assert intersect_isochrones([left, right_touching_edge]) is None
    assert intersect_isochrones([left, corner_touching]) is None


def test_intersect_isochrones_preserves_multipolygon_result() -> None:
    multi_a: dict[str, Any] = {
        "type": "MultiPolygon",
        "coordinates": [
            [[[127.00, 37.50], [127.02, 37.50], [127.02, 37.52], [127.00, 37.52], [127.00, 37.50]]],
            [[[127.06, 37.50], [127.08, 37.50], [127.08, 37.52], [127.06, 37.52], [127.06, 37.50]]],
        ],
    }
    wide_b = _rect(127.01, 37.50, 127.07, 37.52)

    result = intersect_isochrones([multi_a, wide_b])

    assert result is not None
    assert result["type"] == "MultiPolygon"
    geom = shape(result)
    assert geom.contains(Point(127.015, 37.51))
    assert geom.contains(Point(127.065, 37.51))
    assert not geom.contains(Point(127.04, 37.51))


def test_geojson_centroid_returns_geopoint() -> None:
    rect = _rect(127.00, 37.50, 127.04, 37.54)
    centroid = geojson_centroid(rect)
    assert isinstance(centroid, GeoPoint)
    assert (centroid.lat, centroid.lon) == pytest.approx((37.52, 127.02))


def test_rank_candidates_by_preferred_never_filters_and_ranks_more_matches_first() -> None:
    # c1 matches 0 preferred, c2 matches 1 (gym), c3 matches 2 (gym + park)
    c1 = _candidate(1, lon=127.00, lat=37.50)
    c2 = _candidate(2, lon=127.04, lat=37.54)
    c3 = _candidate(3, lon=127.05, lat=37.55)

    gym = _resolved("Gym", _rect(127.03, 37.53, 127.07, 37.57))
    park = _resolved("Park", _rect(127.045, 37.545, 127.07, 37.57))
    required_ignored = _resolved(
        "Work",
        _rect(127.00, 37.50, 127.10, 37.60),
        priority=Priority.REQUIRED,
    )

    ranked = rank_candidates_by_preferred([c1, c2, c3], [required_ignored, gym, park])

    assert [c.location_id for c in ranked] == [3, 2, 1]
    assert ranked[0].matched_preferred == ("Gym", "Park")
    assert ranked[1].matched_preferred == ("Gym",)
    assert ranked[2].matched_preferred == ()


def test_rank_candidates_by_preferred_preserves_all_candidates_when_none_match() -> None:
    c1 = _candidate(1, lon=127.00, lat=37.50)
    c2 = _candidate(2, lon=127.01, lat=37.51)
    far_away = _resolved("FarAway", _rect(128.00, 35.00, 128.10, 35.10))

    ranked = rank_candidates_by_preferred([c1, c2], [far_away])

    assert [c.location_id for c in ranked] == [1, 2]
    assert all(c.matched_preferred == () for c in ranked)


def test_intersect_required_with_preferred_computes_overlap_for_single_preferred() -> None:
    required = _rect(127.00, 37.50, 127.06, 37.56)
    preferred = _rect(127.03, 37.52, 127.09, 37.58)

    overlap = intersect_required_with_preferred(required, [preferred])

    assert overlap is not None
    assert overlap["type"] == "Polygon"
    geom = shape(overlap)
    assert geom.bounds == pytest.approx((127.03, 37.52, 127.06, 37.56))
    assert geom.contains(Point(127.045, 37.54))
    assert not geom.contains(Point(127.01, 37.54))
    assert not geom.contains(Point(127.08, 37.54))


def test_intersect_required_with_preferred_unions_multiple_preferred_polygons() -> None:
    required = _rect(127.00, 37.50, 127.10, 37.56)
    pref_west = _rect(127.01, 37.51, 127.03, 37.54)
    pref_east = _rect(127.07, 37.51, 127.09, 37.54)
    pref_far = _rect(128.00, 35.00, 128.10, 35.10)

    overlap = intersect_required_with_preferred(required, [pref_west, pref_east, pref_far])

    assert overlap is not None
    assert overlap["type"] == "MultiPolygon"
    geom = shape(overlap)
    assert geom.contains(Point(127.02, 37.525))
    assert geom.contains(Point(127.08, 37.525))
    assert not geom.contains(Point(127.05, 37.525))
    assert not geom.contains(Point(128.05, 35.05))


def test_intersect_required_with_preferred_returns_none_when_missing_disjoint_or_touching() -> None:
    required = _rect(127.00, 37.50, 127.05, 37.55)
    disjoint = _rect(127.10, 37.50, 127.15, 37.55)
    edge_touching = _rect(127.05, 37.50, 127.10, 37.55)

    assert intersect_required_with_preferred(None, [disjoint]) is None
    assert intersect_required_with_preferred(required, []) is None
    assert intersect_required_with_preferred(required, [disjoint]) is None
    assert intersect_required_with_preferred(required, [edge_touching]) is None
