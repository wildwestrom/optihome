"""TravelTime Geocoding adapter implementing the ``Geocoder`` port for POIs and landmarks."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from optihome.adapters._traveltime import get_traveltime_client, response_to_dict
from optihome.domain import GeocodedLocation
from optihome.ports import GeocodingError

DEFAULT_WITHIN_COUNTRIES: tuple[str, ...] = ("KR",)


class TravelTimeGeocoder:
    """``Geocoder`` backed by TravelTime's Geocoding API (places, stations, and landmarks)."""

    def __init__(
        self,
        client_factory: Callable[[], Any] | None = None,
        *,
        within_countries: Sequence[str] = DEFAULT_WITHIN_COUNTRIES,
    ) -> None:
        self._client_factory = client_factory
        self._within_countries = list(within_countries)

    def geocode(self, query: str) -> GeocodedLocation | None:
        """Geocode ``query`` via TravelTime Geocoding API, returning ``None`` if no match."""
        cleaned = query.strip()
        if not cleaned:
            return None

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
        if not features:
            return None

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

        return GeocodedLocation(
            query=cleaned,
            lat=lat,
            lon=lon,
            road_address=label,
            jibun_address="",
        )
