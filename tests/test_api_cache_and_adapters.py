"""Tests for SQLite API caching and external service adapters (without live network)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from optihome.adapters.naver_geocoder import NaverGeocoder
from optihome.adapters.sqlite_cache import (
    CachedGeocoder,
    CachedIsochroneProvider,
    SqliteApiCache,
)
from optihome.adapters.traveltime_isochrone import TravelTimeIsochroneProvider
from optihome.domain import GeocodedLocation, GeoPoint, TransportMode
from optihome.ports import GeocodingError, IsochroneError


class _CountingGeocoder:
    def __init__(self, result: GeocodedLocation | None) -> None:
        self.result = result
        self.calls: list[str] = []

    def geocode(self, query: str) -> GeocodedLocation | None:
        self.calls.append(query)
        return self.result


class _CountingIsochroneProvider:
    def __init__(self, geometry: dict[str, Any]) -> None:
        self.geometry = geometry
        self.calls: list[tuple[GeoPoint, int, TransportMode]] = []

    def get_isochrone(
        self,
        point: GeoPoint,
        max_travel_minutes: int,
        transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT,
    ) -> dict[str, Any]:
        self.calls.append((point, max_travel_minutes, transport_mode))
        return self.geometry


def test_cached_geocoder_hits_sqlite_cache_for_normalized_queries(tmp_path: Path) -> None:
    db_path = tmp_path / "api_cache.sqlite"
    expected = GeocodedLocation(
        query="서울특별시 강남구 테헤란로 152",
        lat=37.5000263,
        lon=127.0365456,
        road_address="서울특별시 강남구 테헤란로 152 강남파이낸스센터",
        jibun_address="서울특별시 강남구 역삼동 737 강남파이낸스센터",
    )
    inner = _CountingGeocoder(expected)
    cached = CachedGeocoder(inner=inner, cache=SqliteApiCache(db_path))

    first = cached.geocode("  서울특별시   강남구 테헤란로 152 ")
    assert first == expected
    assert len(inner.calls) == 1

    # Different whitespace / casing should normalize to the same cache key
    # Even with a brand-new SqliteApiCache instance on the same file!
    inner2 = _CountingGeocoder(None)
    cached2 = CachedGeocoder(inner=inner2, cache=SqliteApiCache(db_path))
    second = cached2.geocode("서울특별시 강남구   테헤란로 152")
    assert second == expected
    assert len(inner2.calls) == 0


def test_cached_geocoder_does_not_cache_none_results(tmp_path: Path) -> None:
    db_path = tmp_path / "api_cache.sqlite"
    inner = _CountingGeocoder(None)
    cached = CachedGeocoder(inner=inner, cache=SqliteApiCache(db_path))

    assert cached.geocode("존재하지않는주소") is None
    assert cached.geocode("존재하지않는주소") is None
    assert len(inner.calls) == 2


def test_cached_isochrone_provider_hits_sqlite_cache_for_normalized_params(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "api_cache.sqlite"
    geom: dict[str, Any] = {
        "type": "Polygon",
        "coordinates": [[[127.0, 37.5], [127.1, 37.5], [127.1, 37.6], [127.0, 37.5]]],
    }
    inner = _CountingIsochroneProvider(geom)
    cached = CachedIsochroneProvider(inner=inner, cache=SqliteApiCache(db_path))

    first = cached.get_isochrone(
        GeoPoint(lat=37.5000263, lon=127.0365456),
        max_travel_minutes=30,
        transport_mode=TransportMode.PUBLIC_TRANSPORT,
    )
    assert first == geom
    assert len(inner.calls) == 1

    # Coordinates identical to 5 decimal places hit the same cache entry
    inner2 = _CountingIsochroneProvider({"type": "Polygon", "coordinates": []})
    cached2 = CachedIsochroneProvider(inner=inner2, cache=SqliteApiCache(db_path))
    second = cached2.get_isochrone(
        GeoPoint(lat=37.5000269, lon=127.0365451),
        max_travel_minutes=30,
        transport_mode=TransportMode.PUBLIC_TRANSPORT,
    )
    assert second == geom
    assert len(inner2.calls) == 0

    # Different travel time misses cache and calls inner
    third = cached2.get_isochrone(
        GeoPoint(lat=37.5000263, lon=127.0365456),
        max_travel_minutes=45,
        transport_mode=TransportMode.PUBLIC_TRANSPORT,
    )
    assert third == {"type": "Polygon", "coordinates": []}
    assert len(inner2.calls) == 1


def test_naver_geocoder_parses_payload_and_handles_empty_or_missing_keys() -> None:
    captured: dict[str, Any] = {}

    def fake_http_get(url: str, headers: dict[str, str]) -> dict[str, Any]:
        captured["url"] = url
        captured["headers"] = headers
        return {
            "status": "OK",
            "addresses": [
                {
                    "roadAddress": "서울특별시 강남구 테헤란로 152 강남파이낸스센터",
                    "jibunAddress": "서울특별시 강남구 역삼동 737 강남파이낸스센터",
                    "x": "127.0365456",
                    "y": "37.5000263",
                }
            ],
        }

    geocoder = NaverGeocoder(
        client_id="test-id",
        client_secret="test-secret",
        http_get=fake_http_get,
    )
    loc = geocoder.geocode("서울특별시 강남구 테헤란로 152")
    assert loc is not None
    assert loc.lat == pytest.approx(37.5000263)
    assert loc.lon == pytest.approx(127.0365456)
    assert "강남파이낸스센터" in loc.road_address
    assert captured["headers"]["x-ncp-apigw-api-key-id"] == "test-id"
    assert captured["headers"]["x-ncp-apigw-api-key"] == "test-secret"

    empty_geocoder = NaverGeocoder(
        client_id="test-id",
        client_secret="test-secret",
        http_get=lambda _u, _h: {"status": "OK", "addresses": []},
    )
    assert empty_geocoder.geocode("없는장소") is None

    with pytest.raises(GeocodingError):
        NaverGeocoder(client_id="", client_secret="secret").geocode("서울")


def test_traveltime_isochrone_provider_extracts_geojson_and_validates() -> None:
    geom: dict[str, Any] = {
        "type": "MultiPolygon",
        "coordinates": [[[[127.0, 37.5], [127.1, 37.5], [127.1, 37.6], [127.0, 37.5]]]],
    }

    class _FakeFC:
        def __init__(self, features: list[dict[str, Any]]) -> None:
            self._features = features

        def model_dump(self) -> dict[str, Any]:
            return {"type": "FeatureCollection", "features": self._features}

    class _FakeClient:
        def __init__(self, features: list[dict[str, Any]]) -> None:
            self._features = features
            self.last_travel_time: int | None = None

        def time_map_geojson(
            self,
            arrival_searches: list[Any],
            departure_searches: list[Any],
        ) -> _FakeFC:
            self.last_travel_time = arrival_searches[0].travel_time
            return _FakeFC(self._features)

    fake_client = _FakeClient([{"type": "Feature", "geometry": geom}])
    provider = TravelTimeIsochroneProvider(client_factory=lambda: fake_client)
    result = provider.get_isochrone(GeoPoint(lat=37.5, lon=127.03), max_travel_minutes=25)
    assert result == geom
    assert fake_client.last_travel_time == 1500

    empty_provider = TravelTimeIsochroneProvider(client_factory=lambda: _FakeClient([]))
    with pytest.raises(IsochroneError):
        empty_provider.get_isochrone(GeoPoint(lat=37.5, lon=127.03), max_travel_minutes=25)

    with pytest.raises(IsochroneError):
        provider.get_isochrone(GeoPoint(lat=37.5, lon=127.03), max_travel_minutes=0)
