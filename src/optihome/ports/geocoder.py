"""Port interface for geocoding destination queries into WGS84 coordinates."""

from __future__ import annotations

from typing import Protocol

from optihome.domain import GeocodedLocation


class GeocodingError(RuntimeError):
    """Raised when the geocoding backend fails due to configuration or transport errors."""


class Geocoder(Protocol):
    """Interface for resolving a free-text destination address into a coordinate."""

    def geocode(self, query: str) -> GeocodedLocation | None:
        """Geocode ``query`` and return the best match, or ``None`` if not found."""
        ...
