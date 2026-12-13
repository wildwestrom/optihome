"""Port interface for computing point-to-destination commute travel durations."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol, runtime_checkable

from optihome.domain import GeoPoint, TransportMode


class TravelTimeError(RuntimeError):
    """Raised when a travel-time provider fails or is unavailable."""


@runtime_checkable
class TravelTimeProvider(Protocol):
    """Computes travel durations (in minutes) from candidate origins to one destination."""

    def get_travel_minutes(
        self,
        *,
        origins: Mapping[int, GeoPoint],
        destination: GeoPoint,
        max_travel_minutes: int,
        transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT,
    ) -> dict[int, int | None]:
        """Return travel durations in integer minutes keyed by origin ``location_id``.

        An origin that is unreachable within ``max_travel_minutes`` maps to ``None``.
        Raises ``TravelTimeError`` if the provider is unavailable or fails.
        """
        ...
