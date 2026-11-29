"""Composite ``Geocoder`` adapter that tries multiple geocoders in priority order."""

from __future__ import annotations

from collections.abc import Sequence

from optihome.domain import GeocodedLocation
from optihome.ports import Geocoder


class FallbackGeocoder:
    """``Geocoder`` that delegates through an ordered sequence of geocoders until one matches.

    Only a ``None`` result (no match found) advances to the next geocoder.
    ``GeocodingError`` exceptions propagate immediately so credential, quota, or network
    failures are never silently masked.
    """

    def __init__(self, geocoders: Sequence[Geocoder]) -> None:
        if not geocoders:
            raise ValueError("FallbackGeocoder requires at least one geocoder.")
        self._geocoders: tuple[Geocoder, ...] = tuple(geocoders)

    def geocode(self, query: str) -> GeocodedLocation | None:
        """Try each configured geocoder in order and return the first non-``None`` match."""
        cleaned = query.strip()
        if not cleaned:
            return None
        for geocoder in self._geocoders:
            result = geocoder.geocode(cleaned)
            if result is not None:
                return result
        return None
