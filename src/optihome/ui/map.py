"""Thin UI boundary for constructing and rendering interactive Folium maps."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import folium
from streamlit_folium import st_folium

DEFAULT_CENTER: tuple[float, float] = (37.5665, 126.9780)
DEFAULT_ZOOM: int = 11
DEFAULT_HEIGHT: int = 600


@dataclass(frozen=True, slots=True)
class MapConfig:
    """Viewport settings for an interactive map."""

    center: tuple[float, float] = DEFAULT_CENTER
    zoom: int = DEFAULT_ZOOM
    height: int = DEFAULT_HEIGHT


def build_map(config: MapConfig | None = None) -> folium.Map:
    """Create a Folium map configured for the given viewport."""
    cfg = config or MapConfig()
    return folium.Map(location=list(cfg.center), zoom_start=cfg.zoom)


def render_map(
    config: MapConfig | None = None,
    *,
    key: str = "optihome_map",
) -> dict[str, Any]:
    """Render an interactive map in Streamlit via ``streamlit-folium``."""
    cfg = config or MapConfig()
    fmap = build_map(cfg)
    return dict(
        st_folium(
            fmap,
            key=key,
            height=cfg.height,
            use_container_width=True,
        )
        or {}
    )
