"""Thin UI boundary for constructing and rendering interactive Folium maps."""

from __future__ import annotations

import html
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import folium
from folium.plugins import MarkerCluster
from streamlit_folium import st_folium

from optihome.adapters.geometry import geojson_centroid
from optihome.domain import (
    Candidate,
    CandidateKey,
    Deal,
    HousingType,
    Priority,
    ResolvedCommuteConstraint,
    candidate_key,
)

DEFAULT_CENTER: tuple[float, float] = (37.5665, 126.9780)
DEFAULT_ZOOM: int = 11
SELECTED_CANDIDATE_ZOOM: int = 15
DEFAULT_HEIGHT: int = 600
DEFAULT_CLUSTER_THRESHOLD: int = 30
DEFAULT_MAX_MAP_MARKERS: int = 300
_CLICK_COORD_TOLERANCE_DEG: float = 1e-4
_MAP_RETURNED_OBJECTS: tuple[str, ...] = (
    "last_object_clicked",
    "last_object_clicked_count",
    "last_object_clicked_tooltip",
)

_REQUIRED_PALETTE: tuple[tuple[str, str], ...] = (
    ("#2563eb", "#1d4ed8"),  # blue
    ("#7c3aed", "#6d28d9"),  # violet
    ("#0891b2", "#0e7490"),  # cyan
    ("#db2777", "#be185d"),  # pink
)
_PREFERRED_COLORS: tuple[str, str] = ("#f59e0b", "#d97706")  # amber
_INTERSECTION_COLORS: tuple[str, str] = ("#10b981", "#047857")  # emerald
_PREFERRED_OVERLAP_COLORS: tuple[str, str] = ("#ea580c", "#9a3412")  # vivid orange-coral

REQUIRED_INTERSECTION_LAYER_NAME: str = "필수 통근 권역 교집합"
PREFERRED_OVERLAP_LAYER_NAME: str = "필수 ∩ 선호 중첩 권역"

_HOUSING_LABELS: dict[HousingType, str] = {
    HousingType.APARTMENT: "아파트",
    HousingType.VILLA: "연립·다세대",
    HousingType.OFFICETEL: "오피스텔",
}
_DEAL_LABELS: dict[Deal, str] = {
    Deal.SALE: "매매",
    Deal.JEONSE: "전세",
    Deal.WOLSE: "월세",
}


@dataclass(frozen=True, slots=True)
class MapConfig:
    """Viewport settings for an interactive map."""

    center: tuple[float, float] = DEFAULT_CENTER
    zoom: int = DEFAULT_ZOOM
    height: int = DEFAULT_HEIGHT


def _candidate_label(candidate: Candidate) -> str:
    return candidate.building_name or candidate.address or f"위치 #{candidate.location_id}"


def candidate_marker_tooltip(candidate: Candidate) -> str:
    """Return the deterministic tooltip text for a ``Candidate`` pin."""
    label = _candidate_label(candidate)
    housing_label = _HOUSING_LABELS.get(candidate.housing_type, candidate.housing_type.value)
    deal_label = _DEAL_LABELS.get(candidate.deal, candidate.deal.value)
    return f"{label} ({housing_label}, {deal_label})"


def _candidate_popup_html(candidate: Candidate) -> str:
    title = html.escape(_candidate_label(candidate))
    address_line = f"<br/>{html.escape(candidate.address)}" if candidate.address else ""
    return (
        f"<div style='min-width:160px'>"
        f"<strong>{title}</strong>{address_line}"
        f"</div>"
    )


def _extract_click_coords(map_state: Mapping[str, Any]) -> tuple[float, float] | None:
    clicked = map_state.get("last_object_clicked")
    if not isinstance(clicked, Mapping):
        return None
    lat = clicked.get("lat")
    lng = clicked.get("lng")
    if isinstance(lat, (int, float)) and isinstance(lng, (int, float)):
        return float(lat), float(lng)
    return None


def _extract_click_event(
    map_state: Mapping[str, Any] | None,
) -> tuple[str | None, tuple[float, float] | None, int | None]:
    if not map_state:
        return None, None, None
    raw_tooltip = map_state.get("last_object_clicked_tooltip")
    tooltip = raw_tooltip.strip() if isinstance(raw_tooltip, str) and raw_tooltip.strip() else None
    coords = _extract_click_coords(map_state)
    raw_count = map_state.get("last_object_clicked_count")
    count = raw_count if isinstance(raw_count, int) else None
    return tooltip, coords, count


def map_click_signature(
    map_state: Mapping[str, Any] | None,
) -> tuple[str | None, float | None, float | None, int | None] | None:
    """Return a hashable signature for the latest object click in ``map_state``, or ``None``."""
    tooltip, coords, count = _extract_click_event(map_state)
    if tooltip is None and coords is None:
        return None
    lat, lng = coords if coords is not None else (None, None)
    return (tooltip, lat, lng, count)


def _closest_within_tolerance(
    candidates: Sequence[Candidate],
    lat: float,
    lng: float,
) -> Candidate | None:
    best: Candidate | None = None
    best_dist_sq = _CLICK_COORD_TOLERANCE_DEG**2
    for cand in candidates:
        dist_sq = (cand.lat - lat) ** 2 + (cand.lon - lng) ** 2
        if dist_sq <= best_dist_sq:
            best_dist_sq = dist_sq
            best = cand
    return best


def resolve_clicked_candidate(
    map_state: Mapping[str, Any] | None,
    candidates: Sequence[Candidate],
) -> Candidate | None:
    """Resolve a ``streamlit-folium`` click payload back to the clicked ``Candidate``, if any."""
    if not map_state or not candidates:
        return None

    tooltip, coords, _ = _extract_click_event(map_state)

    if tooltip is not None:
        matches = [c for c in candidates if candidate_marker_tooltip(c) == tooltip]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            if coords is not None:
                return _closest_within_tolerance(matches, coords[0], coords[1]) or matches[0]
            return matches[0]
        # A non-empty tooltip that matches no candidate belongs to a non-candidate marker (e.g., POI).
        return None

    if coords is not None:
        return _closest_within_tolerance(candidates, coords[0], coords[1])

    return None


def _default_viewport(
    resolved_constraints: Sequence[ResolvedCommuteConstraint],
    required_intersection_geojson: Mapping[str, Any] | None,
    selected_candidate: Candidate | None = None,
) -> MapConfig:
    if selected_candidate is not None:
        return MapConfig(
            center=(selected_candidate.lat, selected_candidate.lon),
            zoom=SELECTED_CANDIDATE_ZOOM,
        )
    if required_intersection_geojson is not None:
        centroid = geojson_centroid(required_intersection_geojson)
        if centroid is not None:
            return MapConfig(center=(centroid.lat, centroid.lon), zoom=12)
    if resolved_constraints:
        mean_lat = sum(rc.destination.lat for rc in resolved_constraints) / len(resolved_constraints)
        mean_lon = sum(rc.destination.lon for rc in resolved_constraints) / len(resolved_constraints)
        return MapConfig(center=(mean_lat, mean_lon), zoom=12)
    return MapConfig()


def _isochrone_style(
    fill_color: str,
    stroke_color: str,
    *,
    fill_opacity: float,
    weight: int,
    dash_array: str | None = None,
) -> dict[str, Any]:
    style: dict[str, Any] = {
        "fillColor": fill_color,
        "color": stroke_color,
        "weight": weight,
        "fillOpacity": fill_opacity,
    }
    if dash_array is not None:
        style["dashArray"] = dash_array
    return style


def _build_legend_html(
    *,
    has_required: bool,
    has_preferred: bool,
    has_required_intersection: bool,
    has_preferred_overlap: bool,
) -> str | None:
    entries: list[tuple[str, str, str, str]] = []
    if has_required:
        fill, stroke = _REQUIRED_PALETTE[0]
        entries.append((fill, stroke, "dashed", "필수 통근 권역"))
    if has_preferred:
        fill, stroke = _PREFERRED_COLORS
        entries.append((fill, stroke, "dashed", "선호 통근 권역"))
    if has_required_intersection:
        fill, stroke = _INTERSECTION_COLORS
        entries.append((fill, stroke, "solid", REQUIRED_INTERSECTION_LAYER_NAME))
    if has_preferred_overlap:
        fill, stroke = _PREFERRED_OVERLAP_COLORS
        entries.append((fill, stroke, "solid", PREFERRED_OVERLAP_LAYER_NAME))

    if not entries:
        return None

    rows = "".join(
        "<div style='display:flex;align-items:center;gap:6px;margin-top:3px;'>"
        f"<span style='display:inline-block;width:14px;height:10px;"
        f"background:{fill};opacity:0.65;border:2px {border_style} {stroke};"
        "border-radius:2px;flex-shrink:0;'></span>"
        f"<span>{html.escape(label)}</span>"
        "</div>"
        for fill, stroke, border_style, label in entries
    )
    return (
        "<div id='optihome-map-legend' style='"
        "position:fixed;bottom:18px;left:18px;z-index:1000;"
        "background:rgba(255,255,255,0.92);color:#111827;"
        "padding:8px 10px;border-radius:6px;"
        "box-shadow:0 1px 6px rgba(0,0,0,0.22);"
        "font-size:12px;line-height:1.3;pointer-events:none;'>"
        "<div style='font-weight:600;margin-bottom:2px;'>통근 권역 범례</div>"
        f"{rows}</div>"
    )


def select_map_candidates(
    candidates: Sequence[Candidate],
    *,
    max_markers: int | None = DEFAULT_MAX_MAP_MARKERS,
    selected_candidate_key: CandidateKey | None = None,
) -> list[Candidate]:
    """Return the ranked subset of ``candidates`` to render as interactive map markers.

    Preserves ranked order, returns all candidates when ``max_markers is None`` or
    ``len(candidates) <= max_markers``, and guarantees that the candidate matching
    ``selected_candidate_key`` (if present in ``candidates``) is retained when capped.
    """
    if max_markers is None or len(candidates) <= max_markers:
        return list(candidates)
    if max_markers < 0:
        raise ValueError("max_markers must be non-negative")
    if max_markers == 0:
        return []

    visible = list(candidates[:max_markers])
    if selected_candidate_key is not None and not any(
        candidate_key(cand) == selected_candidate_key for cand in visible
    ):
        for cand in candidates[max_markers:]:
            if candidate_key(cand) == selected_candidate_key:
                visible[-1] = cand
                break
    return visible


def build_map(
    config: MapConfig | None = None,
    *,
    resolved_constraints: Sequence[ResolvedCommuteConstraint] = (),
    required_intersection_geojson: Mapping[str, Any] | None = None,
    preferred_overlap_geojson: Mapping[str, Any] | None = None,
    candidates: Sequence[Candidate] = (),
    selected_candidate_key: CandidateKey | None = None,
    cluster_threshold: int = DEFAULT_CLUSTER_THRESHOLD,
    max_markers: int | None = DEFAULT_MAX_MAP_MARKERS,
) -> folium.Map:
    """Create a Folium map with individual isochrones, intersections, and candidates."""
    visible_candidates = select_map_candidates(
        candidates,
        max_markers=max_markers,
        selected_candidate_key=selected_candidate_key,
    )
    selected_candidate = (
        next(
            (cand for cand in visible_candidates if candidate_key(cand) == selected_candidate_key),
            None,
        )
        if selected_candidate_key is not None
        else None
    )
    cfg = (
        config
        if config is not None
        else _default_viewport(
            resolved_constraints,
            required_intersection_geojson,
            selected_candidate=selected_candidate,
        )
    )
    fmap = folium.Map(location=list(cfg.center), zoom_start=cfg.zoom)

    required_index = 0
    has_preferred = False
    for rc in resolved_constraints:
        if rc.constraint.priority is Priority.REQUIRED:
            fill_color, stroke_color = _REQUIRED_PALETTE[required_index % len(_REQUIRED_PALETTE)]
            required_index += 1
            style = _isochrone_style(
                fill_color,
                stroke_color,
                fill_opacity=0.08,
                weight=2,
                dash_array="6 4",
            )
            layer_name = f"필수: {rc.constraint.label} ({rc.constraint.max_travel_minutes}분)"
        else:
            has_preferred = True
            fill_color, stroke_color = _PREFERRED_COLORS
            style = _isochrone_style(
                fill_color,
                stroke_color,
                fill_opacity=0.10,
                weight=2,
                dash_array="3 5",
            )
            layer_name = f"선호: {rc.constraint.label} ({rc.constraint.max_travel_minutes}분)"

        folium.GeoJson(
            dict(rc.isochrone_geojson),
            name=layer_name,
            style_function=lambda _feat, s=style: s,
        ).add_to(fmap)

    if required_intersection_geojson is not None:
        intersection_style = _isochrone_style(
            _INTERSECTION_COLORS[0],
            _INTERSECTION_COLORS[1],
            fill_opacity=0.22,
            weight=3,
        )
        folium.GeoJson(
            dict(required_intersection_geojson),
            name=REQUIRED_INTERSECTION_LAYER_NAME,
            style_function=lambda _feat, s=intersection_style: s,
        ).add_to(fmap)

    if preferred_overlap_geojson is not None:
        overlap_style = _isochrone_style(
            _PREFERRED_OVERLAP_COLORS[0],
            _PREFERRED_OVERLAP_COLORS[1],
            fill_opacity=0.32,
            weight=3,
        )
        folium.GeoJson(
            dict(preferred_overlap_geojson),
            name=PREFERRED_OVERLAP_LAYER_NAME,
            tooltip=folium.Tooltip(PREFERRED_OVERLAP_LAYER_NAME),
            style_function=lambda _feat, s=overlap_style: s,
        ).add_to(fmap)

    for rc in resolved_constraints:
        is_required = rc.constraint.priority is Priority.REQUIRED
        tooltip = rc.summary_label
        folium.Marker(
            location=[rc.destination.lat, rc.destination.lon],
            tooltip=tooltip,
            popup=html.escape(tooltip),
            icon=folium.Icon(
                color="red" if is_required else "orange",
                icon="briefcase" if is_required else "star",
                prefix="fa",
            ),
        ).add_to(fmap)

    if visible_candidates:
        use_cluster = len(visible_candidates) >= cluster_threshold
        cluster: MarkerCluster | None = None

        for cand in visible_candidates:
            is_selected = (
                selected_candidate_key is not None
                and candidate_key(cand) == selected_candidate_key
            )
            if is_selected:
                pin_color = "purple"
                marker_target: Any = fmap
                z_index_offset = 1000
            else:
                pin_color = "green" if cand.matched_preferred else "blue"
                if use_cluster:
                    if cluster is None:
                        cluster = MarkerCluster(name="후보 매물")
                        cluster.add_to(fmap)
                    marker_target = cluster
                else:
                    marker_target = fmap
                z_index_offset = 0

            marker_kwargs: dict[str, Any] = {}
            if z_index_offset:
                marker_kwargs["z_index_offset"] = z_index_offset
            folium.Marker(
                location=[cand.lat, cand.lon],
                tooltip=candidate_marker_tooltip(cand),
                popup=folium.Popup(_candidate_popup_html(cand), max_width=240),
                icon=folium.Icon(color=pin_color, icon="home", prefix="fa"),
                **marker_kwargs,
            ).add_to(marker_target)

    if (
        resolved_constraints
        or required_intersection_geojson is not None
        or preferred_overlap_geojson is not None
    ):
        folium.LayerControl(collapsed=True).add_to(fmap)

    legend_html = _build_legend_html(
        has_required=required_index > 0,
        has_preferred=has_preferred,
        has_required_intersection=required_intersection_geojson is not None,
        has_preferred_overlap=preferred_overlap_geojson is not None,
    )
    if legend_html is not None:
        root: Any = fmap.get_root()
        root.html.add_child(folium.Element(legend_html))

    return fmap


def render_map(
    config: MapConfig | None = None,
    *,
    resolved_constraints: Sequence[ResolvedCommuteConstraint] = (),
    required_intersection_geojson: Mapping[str, Any] | None = None,
    preferred_overlap_geojson: Mapping[str, Any] | None = None,
    candidates: Sequence[Candidate] = (),
    selected_candidate_key: CandidateKey | None = None,
    cluster_threshold: int = DEFAULT_CLUSTER_THRESHOLD,
    max_markers: int | None = DEFAULT_MAX_MAP_MARKERS,
    key: str = "optihome_map",
) -> dict[str, Any]:
    """Render an interactive map in Streamlit via ``streamlit-folium``."""
    cfg = config or MapConfig()
    fmap = build_map(
        config,
        resolved_constraints=resolved_constraints,
        required_intersection_geojson=required_intersection_geojson,
        preferred_overlap_geojson=preferred_overlap_geojson,
        candidates=candidates,
        selected_candidate_key=selected_candidate_key,
        cluster_threshold=cluster_threshold,
        max_markers=max_markers,
    )
    return dict(
        st_folium(
            fmap,
            key=key,
            height=cfg.height,
            use_container_width=True,
            returned_objects=list(_MAP_RETURNED_OBJECTS),
        )
        or {}
    )
