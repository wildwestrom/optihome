"""Tests for TravelTime Time Filter adapter, SQLite caching, and straight-line fallback."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from optihome.adapters import (
    CachedTravelTimeProvider,
    SqliteApiCache,
    TravelTimeTimeFilterProvider,
    estimate_straight_line_travel_minutes,
    normalize_travel_time_key,
)
from optihome.domain import GeoPoint, TransportMode
from optihome.ports import TravelTimeError

KST = timezone(timedelta(hours=9))


class _FakeTimeFilterClient:
    def __init__(self, responses: list[dict[str, Any]] | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self._responses = list(responses or [])

    def time_filter(
        self,
        *,
        locations: list[Any],
        departure_searches: list[Any],
        arrival_searches: list[Any],
    ) -> dict[str, Any]:
        self.calls.append(
            {
                "locations": locations,
                "departure_searches": departure_searches,
                "arrival_searches": arrival_searches,
            }
        )
        if self._responses:
            return self._responses.pop(0)
        return {"results": [{"search_id": "commute_time_filter", "locations": [], "unreachable": []}]}


def test_traveltime_time_filter_parses_reachable_and_unreachable_durations() -> None:
    fake_client = _FakeTimeFilterClient(
        responses=[
            {
                "results": [
                    {
                        "search_id": "commute_time_filter",
                        "locations": [
                            {"id": "origin_1", "properties": [{"travel_time": 1080}]},  # 18m
                            {"id": "origin_2", "properties": [{"travel_time": 45}]},  # 1m min
                            {"id": "origin_3", "properties": [{"travel_time": 0}]},  # 0m
                        ],
                        "unreachable": ["origin_4"],
                    }
                ]
            }
        ]
    )
    fixed_arrival = datetime(2026, 12, 14, 9, 0, tzinfo=KST)
    provider = TravelTimeTimeFilterProvider(
        client_factory=lambda: fake_client,
        arrival_time_factory=lambda: fixed_arrival,
    )

    origins = {
        1: GeoPoint(lat=37.50, lon=127.03),
        2: GeoPoint(lat=37.51, lon=127.04),
        3: GeoPoint(lat=37.50, lon=127.02),
        4: GeoPoint(lat=37.60, lon=127.15),
    }
    dest = GeoPoint(lat=37.50, lon=127.02)

    result = provider.get_travel_minutes(
        origins=origins,
        destination=dest,
        max_travel_minutes=60,
        transport_mode=TransportMode.PUBLIC_TRANSPORT,
    )

    assert result == {1: 18, 2: 1, 3: 0, 4: None}
    assert len(fake_client.calls) == 1
    search = fake_client.calls[0]["arrival_searches"][0]
    assert search.arrival_location_id == "destination"
    assert search.arrival_time == fixed_arrival
    assert search.travel_time == 3600
    assert set(search.departure_location_ids) == {"origin_1", "origin_2", "origin_3", "origin_4"}


def test_traveltime_time_filter_chunks_large_batches_and_handles_empty_origins() -> None:
    fake_client = _FakeTimeFilterClient(
        responses=[
            {
                "results": [
                    {
                        "search_id": "commute_time_filter",
                        "locations": [
                            {"id": "origin_1", "properties": [{"travel_time": 600}]},
                            {"id": "origin_2", "properties": [{"travel_time": 1200}]},
                        ],
                        "unreachable": [],
                    }
                ]
            },
            {
                "results": [
                    {
                        "search_id": "commute_time_filter",
                        "locations": [
                            {"id": "origin_3", "properties": [{"travel_time": 1800}]},
                        ],
                        "unreachable": [],
                    }
                ]
            },
        ]
    )
    provider = TravelTimeTimeFilterProvider(
        client_factory=lambda: fake_client,
        batch_size=2,
    )
    dest = GeoPoint(lat=37.50, lon=127.02)

    assert (
        provider.get_travel_minutes(origins={}, destination=dest, max_travel_minutes=30) == {}
    )
    assert len(fake_client.calls) == 0

    result = provider.get_travel_minutes(
        origins={
            1: GeoPoint(lat=37.50, lon=127.01),
            2: GeoPoint(lat=37.51, lon=127.02),
            3: GeoPoint(lat=37.52, lon=127.03),
        },
        destination=dest,
        max_travel_minutes=45,
        transport_mode=TransportMode.DRIVING,
    )
    assert result == {1: 10, 2: 20, 3: 30}
    assert len(fake_client.calls) == 2


def test_traveltime_time_filter_raises_travel_time_error_when_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("optihome.adapters._env.load_adapter_env", lambda: None)
    monkeypatch.delenv("TRAVELTIME_APP_ID", raising=False)
    monkeypatch.delenv("TRAVELTIME_API_KEY", raising=False)

    provider = TravelTimeTimeFilterProvider()
    with pytest.raises(TravelTimeError):
        provider.get_travel_minutes(
            origins={1: GeoPoint(lat=37.50, lon=127.03)},
            destination=GeoPoint(lat=37.51, lon=127.04),
            max_travel_minutes=30,
        )


def test_cached_travel_time_provider_caches_per_origin_and_only_fetches_misses(
    tmp_path: Path,
) -> None:
    class _CountingProvider:
        def __init__(self) -> None:
            self.calls: list[set[int]] = []

        def get_travel_minutes(
            self,
            *,
            origins: Mapping[int, GeoPoint],
            destination: GeoPoint,
            max_travel_minutes: int,
            transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT,
        ) -> dict[int, int | None]:
            self.calls.append(set(origins.keys()))
            return {
                loc_id: (None if loc_id == 2 else loc_id * 10)
                for loc_id in origins
            }

    cache = SqliteApiCache(tmp_path / "tt_cache.sqlite")
    inner = _CountingProvider()
    cached = CachedTravelTimeProvider(inner=inner, cache=cache)
    dest = GeoPoint(lat=37.50, lon=127.02)

    p1 = GeoPoint(lat=37.501, lon=127.021)
    p2 = GeoPoint(lat=37.550, lon=127.090)
    p3 = GeoPoint(lat=37.510, lon=127.030)

    # First call: fetches loc 1 (10m) and loc 2 (None / unreachable)
    res1 = cached.get_travel_minutes(
        origins={1: p1, 2: p2},
        destination=dest,
        max_travel_minutes=60,
        transport_mode=TransportMode.PUBLIC_TRANSPORT,
    )
    assert res1 == {1: 10, 2: None}
    assert inner.calls == [{1, 2}]

    # Second call: loc 1 and loc 2 are cache hits (even unreachable None!), only loc 3 hits inner
    res2 = cached.get_travel_minutes(
        origins={1: p1, 2: p2, 3: p3},
        destination=dest,
        max_travel_minutes=60,
        transport_mode=TransportMode.PUBLIC_TRANSPORT,
    )
    assert res2 == {1: 10, 2: None, 3: 30}
    assert inner.calls == [{1, 2}, {3}]

    # Third call with all cached origins makes zero inner calls
    res3 = cached.get_travel_minutes(
        origins={1: p1, 2: p2, 3: p3},
        destination=dest,
        max_travel_minutes=60,
        transport_mode=TransportMode.PUBLIC_TRANSPORT,
    )
    assert res3 == {1: 10, 2: None, 3: 30}
    assert len(inner.calls) == 2

    # Key normalization rounds coordinates deterministically
    assert normalize_travel_time_key(
        GeoPoint(lat=37.501001, lon=127.021001), dest, 60, TransportMode.PUBLIC_TRANSPORT
    ) == normalize_travel_time_key(
        GeoPoint(lat=37.501004, lon=127.021004), dest, 60, TransportMode.PUBLIC_TRANSPORT
    )


def test_straight_line_fallback_is_monotonic_with_distance_and_mode_aware() -> None:
    dest = GeoPoint(lat=37.5000, lon=127.0300)
    same_spot = GeoPoint(lat=37.5000, lon=127.0300)
    near = GeoPoint(lat=37.5100, lon=127.0300)  # ~1.11 km
    far = GeoPoint(lat=37.5500, lon=127.0300)  # ~5.56 km

    assert estimate_straight_line_travel_minutes(same_spot, dest, TransportMode.PUBLIC_TRANSPORT) == 0
    near_pt = estimate_straight_line_travel_minutes(near, dest, TransportMode.PUBLIC_TRANSPORT)
    far_pt = estimate_straight_line_travel_minutes(far, dest, TransportMode.PUBLIC_TRANSPORT)
    assert 0 < near_pt < far_pt

    # Walking takes longer than public transport, which takes longer than driving over same distance
    far_walk = estimate_straight_line_travel_minutes(far, dest, TransportMode.WALKING)
    far_drive = estimate_straight_line_travel_minutes(far, dest, TransportMode.DRIVING)
    assert far_drive <= far_pt < far_walk
