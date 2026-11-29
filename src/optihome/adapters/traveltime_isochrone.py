"""TravelTime isochrone adapter implementing the ``IsochroneProvider`` port."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

from traveltimepy.requests.time_map import (
    Coordinates,
    Cycling,
    Driving,
    PublicTransport,
    TimeMapArrivalSearch,
    Walking,
)

from optihome.adapters._traveltime import get_traveltime_client, response_to_dict
from optihome.domain import GeoPoint, TransportMode
from optihome.ports import IsochroneError

KST = timezone(timedelta(hours=9))


def _next_monday_morning_kst(now: datetime | None = None) -> datetime:
    """Return the next Monday at 09:00 KST for deterministic weekday commute queries."""
    base = (now or datetime.now(KST)).astimezone(KST)
    days_ahead = (7 - base.weekday()) % 7
    if days_ahead == 0:
        days_ahead = 7
    target = (base + timedelta(days=days_ahead)).replace(
        hour=9,
        minute=0,
        second=0,
        microsecond=0,
    )
    return target


def _transport_for_mode(mode: TransportMode) -> Any:
    if mode is TransportMode.PUBLIC_TRANSPORT:
        return PublicTransport()
    if mode is TransportMode.DRIVING:
        return Driving()
    if mode is TransportMode.WALKING:
        return Walking()
    if mode is TransportMode.CYCLING:
        return Cycling()
    raise IsochroneError(f"Unsupported transport mode: {mode}")


class TravelTimeIsochroneProvider:
    """``IsochroneProvider`` backed by TravelTime's GeoJSON Time Map API."""

    def __init__(
        self,
        client_factory: Callable[[], Any] | None = None,
        *,
        arrival_time_factory: Callable[[], datetime] | None = None,
    ) -> None:
        self._client_factory = client_factory
        self._arrival_time_factory = arrival_time_factory or _next_monday_morning_kst

    def get_isochrone(
        self,
        point: GeoPoint,
        max_travel_minutes: int,
        transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT,
    ) -> dict[str, Any]:
        """Fetch a GeoJSON Polygon/MultiPolygon isochrone from TravelTime."""
        if max_travel_minutes <= 0:
            raise IsochroneError("max_travel_minutes must be positive.")

        client = get_traveltime_client(
            client_factory=self._client_factory,
            error_factory=IsochroneError,
        )
        search = TimeMapArrivalSearch(
            id="commute_isochrone",
            coords=Coordinates(lat=point.lat, lng=point.lon),
            arrival_time=self._arrival_time_factory(),
            travel_time=int(max_travel_minutes) * 60,
            transportation=_transport_for_mode(transport_mode),
        )
        try:
            fc = client.time_map_geojson(arrival_searches=[search], departure_searches=[])
        except Exception as exc:
            raise IsochroneError(f"TravelTime API request failed: {exc}") from exc

        data = response_to_dict(fc, label="FeatureCollection", error_factory=IsochroneError)
        features = data.get("features") or []
        if not features:
            raise IsochroneError("TravelTime API returned no isochrone features.")

        first = response_to_dict(features[0], label="Feature", error_factory=IsochroneError)
        geometry = first.get("geometry")
        if not isinstance(geometry, dict) or geometry.get("type") not in (
            "Polygon",
            "MultiPolygon",
        ):
            raise IsochroneError("TravelTime API returned an invalid GeoJSON geometry.")
        return dict(geometry)
