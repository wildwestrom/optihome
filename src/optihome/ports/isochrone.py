"""Port interface for fetching commute isochrone GeoJSON geometries."""

from __future__ import annotations

from typing import Any, Protocol

from optihome.domain import GeoPoint, TransportMode


class IsochroneError(RuntimeError):
    """Raised when the isochrone backend fails due to configuration or transport errors."""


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
