"""TravelTime Time Filter adapter and straight-line distance fallback for commute durations."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

from traveltimepy.requests.common import Coordinates, Location, Property
from traveltimepy.requests.time_filter import TimeFilterArrivalSearch

from optihome.adapters._traveltime import (
    get_traveltime_client,
    next_monday_morning_kst,
    response_to_dict,
    transport_for_mode,
)
from optihome.domain import GeoPoint, TransportMode
from optihome.ports import TravelTimeError

MAX_TIME_FILTER_SECONDS: int = 14_400  # TravelTime Time Filter API cap (4 hours)
DEFAULT_TIME_FILTER_BATCH_SIZE: int = 1_000

_EARTH_RADIUS_KM: float = 6_371.0088
_FALLBACK_SPEED_KMH: dict[TransportMode, float] = {
    TransportMode.PUBLIC_TRANSPORT: 20.0,
    TransportMode.DRIVING: 30.0,
    TransportMode.CYCLING: 15.0,
    TransportMode.WALKING: 4.5,
}


def haversine_km(origin: GeoPoint, destination: GeoPoint) -> float:
    """Return great-circle (Haversine) distance in kilometers between two WGS84 points."""
    lat1 = math.radians(origin.lat)
    lat2 = math.radians(destination.lat)
    dlat = lat2 - lat1
    dlon = math.radians(destination.lon - origin.lon)
    sin_dlat = math.sin(dlat / 2.0)
    sin_dlon = math.sin(dlon / 2.0)
    a = sin_dlat * sin_dlat + math.cos(lat1) * math.cos(lat2) * sin_dlon * sin_dlon
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return _EARTH_RADIUS_KM * c


def estimate_straight_line_travel_minutes(
    origin: GeoPoint,
    destination: GeoPoint,
    transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT,
) -> int:
    """Estimate travel duration in minutes from straight-line distance as a fallback.

    Monotonic with straight-line Haversine distance for any fixed ``transport_mode``.
    """
    distance_km = haversine_km(origin, destination)
    if distance_km < 0.05:
        return 0
    speed_kmh = _FALLBACK_SPEED_KMH.get(transport_mode, 20.0)
    return max(1, round((distance_km / speed_kmh) * 60.0))


def _seconds_to_minutes(seconds: int) -> int:
    if seconds <= 0:
        return 0
    return max(1, round(seconds / 60.0))


class TravelTimeTimeFilterProvider:
    """``TravelTimeProvider`` backed by TravelTime's Time Filter API."""

    def __init__(
        self,
        client_factory: Callable[[], Any] | None = None,
        *,
        arrival_time_factory: Callable[[], datetime] | None = None,
        batch_size: int = DEFAULT_TIME_FILTER_BATCH_SIZE,
    ) -> None:
        if batch_size < 1:
            raise ValueError("batch_size must be at least 1.")
        self._client_factory = client_factory
        self._arrival_time_factory = arrival_time_factory or next_monday_morning_kst
        self._batch_size = batch_size

    def get_travel_minutes(
        self,
        *,
        origins: Mapping[int, GeoPoint],
        destination: GeoPoint,
        max_travel_minutes: int,
        transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT,
    ) -> dict[int, int | None]:
        """Compute travel durations (minutes) from ``origins`` to ``destination`` via Time Filter."""
        if max_travel_minutes <= 0:
            raise TravelTimeError("최대 통근 시간(max_travel_minutes)은 양수여야 합니다.")
        if not origins:
            return {}

        client = get_traveltime_client(
            client_factory=self._client_factory,
            error_factory=TravelTimeError,
        )
        travel_time_seconds = min(MAX_TIME_FILTER_SECONDS, int(max_travel_minutes) * 60)
        arrival_time = self._arrival_time_factory()
        transportation = transport_for_mode(transport_mode, error_factory=TravelTimeError)

        origin_items = list(origins.items())
        out: dict[int, int | None] = {}

        for start in range(0, len(origin_items), self._batch_size):
            batch = origin_items[start : start + self._batch_size]
            id_to_loc: dict[str, int] = {}
            locations: list[Location] = [
                Location(
                    id="destination",
                    coords=Coordinates(lat=destination.lat, lng=destination.lon),
                )
            ]
            departure_ids: list[str] = []
            for loc_id, pt in batch:
                key_id = f"origin_{loc_id}"
                id_to_loc[key_id] = loc_id
                departure_ids.append(key_id)
                locations.append(
                    Location(id=key_id, coords=Coordinates(lat=pt.lat, lng=pt.lon))
                )

            search = TimeFilterArrivalSearch(
                id="commute_time_filter",
                departure_location_ids=departure_ids,
                arrival_location_id="destination",
                arrival_time=arrival_time,
                travel_time=travel_time_seconds,
                transportation=transportation,
                properties=[Property.TRAVEL_TIME],
            )
            try:
                raw_response = client.time_filter(
                    locations=locations,
                    departure_searches=[],
                    arrival_searches=[search],
                )
            except Exception as exc:
                raise TravelTimeError(f"TravelTime Time Filter 요청에 실패했습니다: {exc}") from exc

            data = response_to_dict(
                raw_response,
                label="TimeFilterResponse",
                error_factory=TravelTimeError,
            )
            results = data.get("results") or []
            if not results:
                raise TravelTimeError("TravelTime Time Filter API가 결과를 반환하지 않았습니다.")

            first = response_to_dict(
                results[0],
                label="TimeFilterResult",
                error_factory=TravelTimeError,
            )
            batch_out: dict[int, int | None] = {loc_id: None for loc_id, _ in batch}
            for item in first.get("locations") or []:
                loc_dict = response_to_dict(
                    item,
                    label="TimeFilterLocation",
                    error_factory=TravelTimeError,
                )
                raw_id = loc_dict.get("id")
                if not isinstance(raw_id, str) or raw_id not in id_to_loc:
                    continue
                props = loc_dict.get("properties") or []
                if not props:
                    continue
                prop_dict = response_to_dict(
                    props[0],
                    label="TimeFilterProperty",
                    error_factory=TravelTimeError,
                )
                travel_sec = prop_dict.get("travel_time")
                if isinstance(travel_sec, (int, float)) and not isinstance(travel_sec, bool):
                    batch_out[id_to_loc[raw_id]] = _seconds_to_minutes(int(travel_sec))
            out.update(batch_out)

        return out
