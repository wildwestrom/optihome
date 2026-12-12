"""TravelTime isochrone adapter implementing the ``IsochroneProvider`` port."""

from __future__ import annotations

import time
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
from optihome.domain import (
    GeoPoint,
    IsochroneDiagnostics,
    TransportMode,
    summarize_geojson,
)
from optihome.ports import IsochroneError, IsochroneLookupResult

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
    raise IsochroneError(f"지원하지 않는 이동 수단입니다: {mode}")


class TravelTimeIsochroneProvider:
    """``IsochroneProvider`` backed by TravelTime's GeoJSON Time Map API."""

    def __init__(
        self,
        client_factory: Callable[[], Any] | None = None,
        *,
        arrival_time_factory: Callable[[], datetime] | None = None,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._client_factory = client_factory
        self._arrival_time_factory = arrival_time_factory or _next_monday_morning_kst
        self._clock = clock

    def get_isochrone_with_diagnostics(
        self,
        point: GeoPoint,
        max_travel_minutes: int,
        transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT,
    ) -> IsochroneLookupResult:
        """Fetch a GeoJSON Polygon/MultiPolygon isochrone with summarized geometry metrics."""
        if max_travel_minutes <= 0:
            raise IsochroneError("최대 통근 시간(max_travel_minutes)은 양수여야 합니다.")

        start = self._clock()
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
            raise IsochroneError(f"TravelTime API 요청에 실패했습니다: {exc}") from exc

        data = response_to_dict(fc, label="FeatureCollection", error_factory=IsochroneError)
        features = data.get("features") or []
        if not features:
            raise IsochroneError("TravelTime API가 통근 권역(isochrone) 데이터를 반환하지 않았습니다.")

        first = response_to_dict(features[0], label="Feature", error_factory=IsochroneError)
        geometry = first.get("geometry")
        if not isinstance(geometry, dict) or geometry.get("type") not in (
            "Polygon",
            "MultiPolygon",
        ):
            raise IsochroneError("TravelTime API가 올바르지 않은 GeoJSON geometry를 반환했습니다.")
        geom_dict = dict(geometry)
        return IsochroneLookupResult(
            geometry=geom_dict,
            diagnostics=IsochroneDiagnostics(
                destination_label="",
                destination_query="",
                max_travel_minutes=int(max_travel_minutes),
                transport_mode=transport_mode,
                cache_hit=False,
                geometry_summary=summarize_geojson(geom_dict),
                duration_ms=max(0.0, (self._clock() - start) * 1000.0),
            ),
        )

    def get_isochrone(
        self,
        point: GeoPoint,
        max_travel_minutes: int,
        transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT,
    ) -> dict[str, Any]:
        """Fetch a GeoJSON Polygon/MultiPolygon isochrone from TravelTime."""
        return self.get_isochrone_with_diagnostics(
            point=point,
            max_travel_minutes=max_travel_minutes,
            transport_mode=transport_mode,
        ).geometry
