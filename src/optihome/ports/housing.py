"""Port interface for querying geocoded housing transactions within an area."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from optihome.domain import Deal, HousingType, Transaction


@dataclass(frozen=True, slots=True)
class HousingQueryResult:
    """Geocoded transactions paired with raw polygon record and un-geocoded exclusion counts."""

    transactions: list[Transaction]
    raw_record_count: int
    excluded_precision_none: int = 0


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


@runtime_checkable
class DiagnosticHousingRepository(Protocol):
    """Extended ``HousingRepository`` seam exposing raw and un-geocoded (``none``) record counts."""

    def query_transactions_with_diagnostics(
        self,
        area_geojson: Mapping[str, Any],
        *,
        housing_types: Sequence[HousingType] | None = None,
        deals: Sequence[Deal] | None = None,
    ) -> HousingQueryResult:
        """Return geocoded transactions alongside raw record and un-geocoded (``none``) drop counts."""
        ...
