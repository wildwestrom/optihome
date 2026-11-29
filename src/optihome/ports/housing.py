"""Port interface for querying geocoded housing transactions within an area."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Protocol

from optihome.domain import Deal, HousingType, Transaction


class HousingRepository(Protocol):
    """Interface for spatial queries over geocoded housing transactions."""

    def query_transactions_in_area(
        self,
        area_geojson: Mapping[str, Any],
        *,
        housing_types: Sequence[HousingType] | None = None,
        deals: Sequence[Deal] | None = None,
    ) -> list[Transaction]:
        """Return geocoded transactions inside a GeoJSON Polygon or MultiPolygon."""
        ...
