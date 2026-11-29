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
    Deal,
    Priority,
    ResolvedCommuteConstraint,
)

DEFAULT_CENTER: tuple[float, float] = (37.5665, 126.9780)
DEFAULT_ZOOM: int = 11
DEFAULT_HEIGHT: int = 600
DEFAULT_CLUSTER_THRESHOLD: int = 30

_REQUIRED_PALETTE: tuple[tuple[str, str], ...] = (
    ("#2563eb", "#1d4ed8"),  # blue
    ("#7c3aed", "#6d28d9"),  # violet
    ("#0891b2", "#0e7490"),  # cyan
    ("#db2777", "#be185d"),  # pink
)
_PREFERRED_COLORS: tuple[str, str] = ("#f59e0b", "#d97706")  # amber
_INTERSECTION_COLORS: tuple[str, str] = ("#10b981", "#047857")  # emerald


@dataclass(frozen=True, slots=True)
class MapConfig:
    """Viewport settings for an interactive map."""

    center: tuple[float, float] = DEFAULT_CENTER
    zoom: int = DEFAULT_ZOOM
    height: int = DEFAULT_HEIGHT


def _format_price(candidate: Candidate) -> str:
    if candidate.deal is Deal.WOLSE:
        return (
            f"{candidate.latest_amount_manwon:,}만원 / "
            f"월 {candidate.latest_monthly_rent_manwon:,}만원"
        )
    return f"{candidate.latest_amount_manwon:,}만원"


def _candidate_label(candidate: Candidate) -> str:
    return candidate.building_name or candidate.address or f"Location #{candidate.location_id}"


def _candidate_popup_html(candidate: Candidate) -> str:
    title = html.escape(_candidate_label(candidate))
    address = html.escape(candidate.address)
    price = html.escape(_format_price(candidate))
    area = (
        f"{candidate.latest_floor_space:.1f} m²"
        if candidate.latest_floor_space is not None
        else "N/A"
    )
    preferred_line = ""
    if candidate.matched_preferred:
        matched_text = html.escape(", ".join(candidate.matched_preferred))
        preferred_line = f"<br/>Preferred matches: {matched_text}"
    return (
        f"<div style='min-width:180px'>"
        f"<strong>{title}</strong><br/>"
        f"{address}<br/>"
        f"Type: {html.escape(candidate.housing_type.value)} | Deal: {html.escape(candidate.deal.value)}<br/>"
        f"Latest: {price}<br/>"
        f"Floor space: {html.escape(area)}<br/>"
        f"Transactions: {candidate.transaction_count} | Precision: {html.escape(candidate.precision.value)}"
        f"{preferred_line}"
        f"</div>"
    )


def _default_viewport(
    resolved_constraints: Sequence[ResolvedCommuteConstraint],
    required_intersection_geojson: Mapping[str, Any] | None,
) -> MapConfig:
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


def build_map(
    config: MapConfig | None = None,
    *,
    resolved_constraints: Sequence[ResolvedCommuteConstraint] = (),
    required_intersection_geojson: Mapping[str, Any] | None = None,
    candidates: Sequence[Candidate] = (),
    cluster_threshold: int = DEFAULT_CLUSTER_THRESHOLD,
) -> folium.Map:
    """Create a Folium map with individual isochrones, required intersection, and candidates."""
    cfg = (
        config
        if config is not None
        else _default_viewport(resolved_constraints, required_intersection_geojson)
    )
    fmap = folium.Map(location=list(cfg.center), zoom_start=cfg.zoom)

    required_index = 0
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
            layer_name = f"Required: {rc.constraint.label} ({rc.constraint.max_travel_minutes}m)"
        else:
            fill_color, stroke_color = _PREFERRED_COLORS
            style = _isochrone_style(
                fill_color,
                stroke_color,
                fill_opacity=0.10,
                weight=2,
                dash_array="3 5",
            )
            layer_name = f"Preferred: {rc.constraint.label} ({rc.constraint.max_travel_minutes}m)"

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
            name="Required Intersection",
            style_function=lambda _feat, s=intersection_style: s,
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

    if candidates:
        target: Any = fmap
        if len(candidates) >= cluster_threshold:
            target = MarkerCluster(name="Candidates").add_to(fmap)

        for cand in candidates:
            label = _candidate_label(cand)
            pin_color = "green" if cand.matched_preferred else "blue"
            folium.Marker(
                location=[cand.lat, cand.lon],
                tooltip=f"{label} ({cand.housing_type.value}, {cand.deal.value})",
                popup=folium.Popup(_candidate_popup_html(cand), max_width=280),
                icon=folium.Icon(color=pin_color, icon="home", prefix="fa"),
            ).add_to(target)

    if resolved_constraints or required_intersection_geojson is not None:
        folium.LayerControl(collapsed=True).add_to(fmap)

    return fmap


def render_map(
    config: MapConfig | None = None,
    *,
    resolved_constraints: Sequence[ResolvedCommuteConstraint] = (),
    required_intersection_geojson: Mapping[str, Any] | None = None,
    candidates: Sequence[Candidate] = (),
    cluster_threshold: int = DEFAULT_CLUSTER_THRESHOLD,
    key: str = "optihome_map",
) -> dict[str, Any]:
    """Render an interactive map in Streamlit via ``streamlit-folium``."""
    cfg = config or MapConfig()
    fmap = build_map(
        config,
        resolved_constraints=resolved_constraints,
        required_intersection_geojson=required_intersection_geojson,
        candidates=candidates,
        cluster_threshold=cluster_threshold,
    )
    return dict(
        st_folium(
            fmap,
            key=key,
            height=cfg.height,
            use_container_width=True,
        )
        or {}
    )
