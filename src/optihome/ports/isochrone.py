"""Port interface for fetching commute isochrone GeoJSON geometries."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from optihome.domain import GeoPoint, IsochroneDiagnostics, TransportMode


class IsochroneError(RuntimeError):
    """Raised when the isochrone backend fails due to configuration or transport errors."""


@dataclass(frozen=True, slots=True)
class IsochroneLookupResult:
    """GeoJSON isochrone geometry paired with summarized geometry and cache diagnostics."""

    geometry: dict[str, Any]
    diagnostics: IsochroneDiagnostics


class IsochroneProvider(Protocol):
    """Interface for fetching a commute isochrone GeoJSON Polygon or MultiPolygon."""

    def get_isochrone(
        self,
        point: GeoPoint,
        max_travel_minutes: int,
        transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT,
    ) -> dict[str, Any]:
        """Return a GeoJSON Polygon/MultiPolygon reachable within ``max_travel_minutes``."""
        ...


@runtime_checkable
class DiagnosticIsochroneProvider(Protocol):
    """Extended ``IsochroneProvider`` seam exposing cache and geometry summary diagnostics."""

    def get_isochrone_with_diagnostics(
        self,
        point: GeoPoint,
        max_travel_minutes: int,
        transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT,
    ) -> IsochroneLookupResult:
        """Return both the GeoJSON geometry and diagnostic metadata."""
        ...
