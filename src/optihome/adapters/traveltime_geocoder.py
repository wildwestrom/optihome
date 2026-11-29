"""TravelTime Geocoding adapter implementing the ``Geocoder`` port for POIs and landmarks."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from dotenv import load_dotenv
from traveltime import client as default_traveltime_client

from optihome.domain import GeocodedLocation
from optihome.ports import GeocodingError

DEFAULT_WITHIN_COUNTRIES: tuple[str, ...] = ("KR",)


def _to_dict(obj: Any, *, label: str) -> dict[str, Any]:
    if hasattr(obj, "model_dump"):
        dumped = obj.model_dump()
        if isinstance(dumped, dict):
            return dumped
    if isinstance(obj, dict):
        return obj
    try:
        return dict(obj)
    except (TypeError, ValueError) as exc:
        raise GeocodingError(f"TravelTime Geocoding returned unexpected {label} structure.") from exc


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

    def _get_client(self) -> Any:
        if self._client_factory is not None:
            return self._client_factory()
        load_dotenv()
        try:
            return default_traveltime_client()
        except KeyError as exc:
            raise GeocodingError(
                f"Missing TravelTime credential environment variable: {exc}"
            ) from exc

    def geocode(self, query: str) -> GeocodedLocation | None:
        """Geocode ``query`` via TravelTime Geocoding API, returning ``None`` if no match."""
        cleaned = query.strip()
        if not cleaned:
            return None

        client = self._get_client()
        try:
            fc = client.geocoding(
                query=cleaned,
                within_countries=self._within_countries,
                limit=1,
            )
        except Exception as exc:
            raise GeocodingError(f"TravelTime Geocoding request failed: {exc}") from exc

        data = _to_dict(fc, label="FeatureCollection")
        features = data.get("features") or []
        if not features:
            return None

        first = _to_dict(features[0], label="Feature")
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
