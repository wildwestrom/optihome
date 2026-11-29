"""TravelTime isochrone adapter implementing the ``IsochroneProvider`` port."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

from dotenv import load_dotenv
from traveltime import client as default_traveltime_client
from traveltimepy.requests.time_map import (
    Coordinates,
    Cycling,
    Driving,
    PublicTransport,
    TimeMapArrivalSearch,
    Walking,
)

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

    def _get_client(self) -> Any:
        if self._client_factory is not None:
            return self._client_factory()
        load_dotenv()
        try:
            return default_traveltime_client()
        except KeyError as exc:
            raise IsochroneError(
                f"Missing TravelTime credential environment variable: {exc}"
            ) from exc

    def get_isochrone(
        self,
        point: GeoPoint,
        max_travel_minutes: int,
        transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT,
    ) -> dict[str, Any]:
        """Fetch a GeoJSON Polygon/MultiPolygon isochrone from TravelTime."""
        if max_travel_minutes <= 0:
            raise IsochroneError("max_travel_minutes must be positive.")

        client = self._get_client()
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

        data = fc.model_dump() if hasattr(fc, "model_dump") else dict(fc)
        features = data.get("features") or []
        if not features:
            raise IsochroneError("TravelTime API returned no isochrone features.")
        geometry = features[0].get("geometry")
        if not isinstance(geometry, dict) or geometry.get("type") not in (
            "Polygon",
            "MultiPolygon",
        ):
            raise IsochroneError("TravelTime API returned an invalid GeoJSON geometry.")
        return dict(geometry)
