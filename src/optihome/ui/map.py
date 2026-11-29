"""Thin UI boundary for constructing and rendering interactive Folium maps."""

from __future__ import annotations

import html
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import folium
from folium.plugins import MarkerCluster
from streamlit_folium import st_folium

from optihome.domain import Candidate, Deal, GeocodedLocation

DEFAULT_CENTER: tuple[float, float] = (37.5665, 126.9780)
DEFAULT_ZOOM: int = 11
DEFAULT_HEIGHT: int = 600
DEFAULT_CLUSTER_THRESHOLD: int = 30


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
    return (
        f"<div style='min-width:180px'>"
        f"<strong>{title}</strong><br/>"
        f"{address}<br/>"
        f"Type: {html.escape(candidate.housing_type.value)} | Deal: {html.escape(candidate.deal.value)}<br/>"
        f"Latest: {price}<br/>"
        f"Floor space: {html.escape(area)}<br/>"
        f"Transactions: {candidate.transaction_count} | Precision: {html.escape(candidate.precision.value)}"
        f"</div>"
    )


def build_map(
    config: MapConfig | None = None,
    *,
    isochrone_geojson: Mapping[str, Any] | None = None,
    destination: GeocodedLocation | None = None,
    candidates: Sequence[Candidate] = (),
    cluster_threshold: int = DEFAULT_CLUSTER_THRESHOLD,
) -> folium.Map:
    """Create a Folium map with optional isochrone polygon, destination, and candidate pins."""
    if config is not None:
        cfg = config
    elif destination is not None:
        cfg = MapConfig(center=(destination.lat, destination.lon), zoom=12)
    else:
        cfg = MapConfig()

    fmap = folium.Map(location=list(cfg.center), zoom_start=cfg.zoom)

    if isochrone_geojson is not None:
        folium.GeoJson(
            dict(isochrone_geojson),
            name="Commute Isochrone",
            style_function=lambda _feat: {
                "fillColor": "#2563eb",
                "color": "#1d4ed8",
                "weight": 2,
                "fillOpacity": 0.16,
            },
        ).add_to(fmap)

    if destination is not None:
        folium.Marker(
            location=[destination.lat, destination.lon],
            tooltip=f"Destination: {destination.display_address}",
            popup=html.escape(destination.display_address),
            icon=folium.Icon(color="red", icon="briefcase", prefix="fa"),
        ).add_to(fmap)

    if candidates:
        target: Any = fmap
        if len(candidates) >= cluster_threshold:
            target = MarkerCluster(name="Candidates").add_to(fmap)

        for cand in candidates:
            label = _candidate_label(cand)
            folium.Marker(
                location=[cand.lat, cand.lon],
                tooltip=f"{label} ({cand.housing_type.value}, {cand.deal.value})",
                popup=folium.Popup(_candidate_popup_html(cand), max_width=280),
                icon=folium.Icon(color="blue", icon="home", prefix="fa"),
            ).add_to(target)

    return fmap


def render_map(
    config: MapConfig | None = None,
    *,
    isochrone_geojson: Mapping[str, Any] | None = None,
    destination: GeocodedLocation | None = None,
    candidates: Sequence[Candidate] = (),
    cluster_threshold: int = DEFAULT_CLUSTER_THRESHOLD,
    key: str = "optihome_map",
) -> dict[str, Any]:
    """Render an interactive map in Streamlit via ``streamlit-folium``."""
    cfg = config or MapConfig()
    fmap = build_map(
        config,
        isochrone_geojson=isochrone_geojson,
        destination=destination,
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
