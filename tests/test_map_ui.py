"""Tests for the thin map rendering UI boundary (optihome.ui.map)."""

from __future__ import annotations

import folium

from optihome.ui.map import DEFAULT_CENTER, DEFAULT_ZOOM, MapConfig, build_map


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
