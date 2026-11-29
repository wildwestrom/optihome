"""TravelTime Geocoding adapter implementing the ``Geocoder`` port for POIs and landmarks."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from typing import Any

from optihome.adapters._traveltime import get_traveltime_client, response_to_dict
from optihome.domain import GeocodedLocation
from optihome.ports import GeocodeLookupResult, GeocodingError

DEFAULT_WITHIN_COUNTRIES: tuple[str, ...] = ("KR",)


class TravelTimeGeocoder:
    """``Geocoder`` backed by TravelTime's Geocoding API (places, stations, and landmarks)."""

    provider_name = "traveltime"

    def __init__(
        self,
        client_factory: Callable[[], Any] | None = None,
        *,
        within_countries: Sequence[str] = DEFAULT_WITHIN_COUNTRIES,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._client_factory = client_factory
        self._within_countries = list(within_countries)
        self._clock = clock

    def geocode_with_diagnostics(self, query: str) -> GeocodeLookupResult:
        """Geocode ``query`` via TravelTime Geocoding API and return provider diagnostics."""
        cleaned = query.strip()
        if not cleaned:
            return GeocodeLookupResult.empty()

        start = self._clock()
        client = get_traveltime_client(
            client_factory=self._client_factory,
            error_factory=GeocodingError,
        )
        try:
            fc = client.geocoding(
                query=cleaned,
                within_countries=self._within_countries,
                limit=1,
            )
        except Exception as exc:
            raise GeocodingError(f"TravelTime Geocoding request failed: {exc}") from exc

        data = response_to_dict(fc, label="FeatureCollection", error_factory=GeocodingError)
        features = data.get("features") or []
        duration_ms = max(0.0, (self._clock() - start) * 1000.0)
        if not features:
            return GeocodeLookupResult.not_found(
                query=cleaned,
                duration_ms=duration_ms,
                attempted_providers=(self.provider_name,),
            )

        first = response_to_dict(features[0], label="Feature", error_factory=GeocodingError)
        geometry = first.get("geometry")
        if not isinstance(geometry, dict):
            raise GeocodingError("TravelTime Geocoding response missing geometry.")

        coordinates = geometry.get("coordinates")
        if not isinstance(coordinates, (list, tuple)) or len(coordinates) < 2:
            raise GeocodingError("TravelTime Geocoding response missing coordinates.")

        try:
            lon = float(coordinates[0])
            lat = float(coordinates[1])
        except (TypeError, ValueError) as exc:
            raise GeocodingError("TravelTime Geocoding response has invalid coordinates.") from exc

        raw_properties = first.get("properties")
        properties = raw_properties if isinstance(raw_properties, dict) else {}
        label = str(properties.get("label") or properties.get("name") or "")

        location = GeocodedLocation(
            query=cleaned,
            lat=lat,
            lon=lon,
            road_address=label,
            jibun_address="",
        )
        return GeocodeLookupResult.matched(
            location,
            query=cleaned,
            provider=self.provider_name,
            provider_role="primary",
            cache_hit=False,
            duration_ms=duration_ms,
            attempted_providers=(self.provider_name,),
        )

    def geocode(self, query: str) -> GeocodedLocation | None:
        """Geocode ``query`` via TravelTime Geocoding API, returning ``None`` if no match."""
        return self.geocode_with_diagnostics(query).location
