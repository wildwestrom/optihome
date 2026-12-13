"""Shapely-backed GIS adapter for isochrone intersection and preferred ranking."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from shapely import make_valid, prepare
from shapely.geometry import (
    GeometryCollection,
    MultiPolygon,
    Point,
    Polygon,
    mapping,
    shape,
)
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from optihome.domain.models import (
    Candidate,
    GeoPoint,
    Priority,
    ResolvedCommuteConstraint,
)


def _extract_polygonal(geom: BaseGeometry) -> Polygon | MultiPolygon | None:
    """Extract only 2D polygonal area from a shapely geometry, discarding points/lines."""
    if geom.is_empty:
        return None
    if isinstance(geom, Polygon):
        return geom if geom.area > 0 else None
    if isinstance(geom, MultiPolygon):
        polys = [p for p in geom.geoms if not p.is_empty and p.area > 0]
        if not polys:
            return None
        return polys[0] if len(polys) == 1 else MultiPolygon(polys)
    if isinstance(geom, GeometryCollection):
        collected: list[Polygon] = []
        for sub in geom.geoms:
            extracted = _extract_polygonal(sub)
            if isinstance(extracted, Polygon):
                collected.append(extracted)
            elif isinstance(extracted, MultiPolygon):
                collected.extend(extracted.geoms)
        if not collected:
            return None
        return collected[0] if len(collected) == 1 else MultiPolygon(collected)
    return None


def _tuples_to_lists(obj: Any) -> Any:
    """Recursively convert coordinate tuples from shapely ``mapping()`` to JSON lists."""
    if isinstance(obj, tuple):
        return [_tuples_to_lists(item) for item in obj]
    if isinstance(obj, list):
        return [_tuples_to_lists(item) for item in obj]
    if isinstance(obj, dict):
        return {k: _tuples_to_lists(v) for k, v in obj.items()}
    return obj


def _parse_polygonal(geojson: Mapping[str, Any]) -> Polygon | MultiPolygon | None:
    """Parse and repair a GeoJSON Polygon/MultiPolygon into a valid shapely geometry."""
    geom = make_valid(shape(geojson))
    return _extract_polygonal(geom)


def intersect_isochrones(
    isochrones: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    """Compute the 2D geometric intersection of one or more GeoJSON isochrone polygons.

    Returns a GeoJSON ``Polygon`` or ``MultiPolygon`` dict when the intersection has
    positive area, or ``None`` when the input is empty or the polygons do not overlap
    (including touching only at a point or along a 1D edge).
    """
    if not isochrones:
        return None

    acc: BaseGeometry | None = None
    for geojson in isochrones:
        geom = _parse_polygonal(geojson)
        if geom is None:
            return None
        if acc is None:
            acc = geom
        else:
            acc = acc.intersection(geom)
            if acc.is_empty:
                return None

    if acc is None:
        return None
    polygonal = _extract_polygonal(acc)
    if polygonal is None:
        return None
    result: dict[str, Any] = _tuples_to_lists(mapping(polygonal))
    return result


def intersect_required_with_preferred(
    required_intersection: Mapping[str, Any] | None,
    preferred_isochrones: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    """Compute the 2D overlap between ``required_intersection`` and any preferred isochrone.

    Intersects ``required_intersection`` with the geometric union of all valid
    ``preferred_isochrones`` so the highlighted zone matches every area inside the
    required commute intersection that satisfies at least one preferred constraint.
    Returns ``None`` when there is no required intersection, no preferred isochrones,
    or no positive-area overlap.
    """
    if required_intersection is None or not preferred_isochrones:
        return None

    req_geom = _parse_polygonal(required_intersection)
    if req_geom is None:
        return None

    pref_geoms = [
        geom
        for iso in preferred_isochrones
        if (geom := _parse_polygonal(iso)) is not None
    ]
    if not pref_geoms:
        return None

    pref_union = pref_geoms[0] if len(pref_geoms) == 1 else unary_union(pref_geoms)
    overlap = _extract_polygonal(req_geom.intersection(pref_union))
    if overlap is None:
        return None
    result: dict[str, Any] = _tuples_to_lists(mapping(overlap))
    return result


def geojson_centroid(geojson: Mapping[str, Any]) -> GeoPoint | None:
    """Return the WGS84 centroid of a GeoJSON polygon, or ``None`` if empty."""
    geom = _parse_polygonal(geojson)
    if geom is None:
        return None
    centroid = geom.centroid
    return GeoPoint(lat=float(centroid.y), lon=float(centroid.x))


def annotate_preferred_matches(
    candidates: Sequence[Candidate],
    preferred_constraints: Sequence[ResolvedCommuteConstraint],
) -> list[Candidate]:
    """Annotate each candidate with the labels of preferred commute constraints it satisfies.

    Never removes or reorders candidates; non-preferred constraints are ignored.
    """
    prepared: list[tuple[str, Polygon | MultiPolygon]] = []
    for rc in preferred_constraints:
        if rc.constraint.priority is not Priority.PREFERRED:
            continue
        geom = _parse_polygonal(rc.isochrone_geojson)
        if geom is not None:
            prepare(geom)
            prepared.append((rc.constraint.label, geom))

    if not prepared:
        return list(candidates)

    annotated: list[Candidate] = []
    for cand in candidates:
        point = Point(cand.lon, cand.lat)
        matched = tuple(label for label, geom in prepared if geom.covers(point))
        annotated.append(replace(cand, matched_preferred=matched))
    return annotated


def rank_candidates_by_preferred(
    candidates: Sequence[Candidate],
    preferred_constraints: Sequence[ResolvedCommuteConstraint],
) -> list[Candidate]:
    """Rank candidates by how many preferred commute constraints they satisfy.

    Never removes any candidate from the result set. Non-preferred constraints in
    ``preferred_constraints`` are ignored. Candidates matching more preferred
    constraints are ranked earlier; ties preserve input order.
    """
    annotated = annotate_preferred_matches(candidates, preferred_constraints)
    annotated.sort(key=lambda c: len(c.matched_preferred), reverse=True)
    return annotated
