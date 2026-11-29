"""Tests for SQLite API caching and external service adapters (without live network)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from optihome.adapters.fallback_geocoder import FallbackGeocoder
from optihome.adapters.naver_geocoder import NaverGeocoder
from optihome.adapters.sqlite_cache import (
    CachedGeocoder,
    CachedIsochroneProvider,
    SqliteApiCache,
)
from optihome.adapters.traveltime_geocoder import TravelTimeGeocoder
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


def test_traveltime_geocoder_parses_feature_collection_and_handles_edge_cases() -> None:
    class _FakeFC:
        def __init__(self, features: list[dict[str, Any]]) -> None:
            self._features = features

        def model_dump(self) -> dict[str, Any]:
            return {"type": "FeatureCollection", "features": self._features}

    class _FakeGeocodingClient:
        def __init__(self, response: Any) -> None:
            self._response = response
            self.calls: list[dict[str, Any]] = []

        def geocoding(
            self,
            *,
            query: str,
            within_countries: list[str] | None = None,
            limit: int | None = None,
        ) -> Any:
            self.calls.append(
                {"query": query, "within_countries": within_countries, "limit": limit}
            )
            if isinstance(self._response, Exception):
                raise self._response
            return self._response

    # Pydantic-like FeatureCollection with label
    pydantic_client = _FakeGeocodingClient(
        _FakeFC(
            [
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [127.027621, 37.497942]},
                    "properties": {
                        "name": "Gangnam Station",
                        "label": "Gangnam Station, Seocho-gu, Seoul, South Korea",
                    },
                }
            ]
        )
    )
    geocoder = TravelTimeGeocoder(client_factory=lambda: pydantic_client)
    loc = geocoder.geocode("  Gangnam Station  ")
    assert loc == GeocodedLocation(
        query="Gangnam Station",
        lat=pytest.approx(37.497942),
        lon=pytest.approx(127.027621),
        road_address="Gangnam Station, Seocho-gu, Seoul, South Korea",
        jibun_address="",
    )
    assert pydantic_client.calls == [
        {"query": "Gangnam Station", "within_countries": ["KR"], "limit": 1}
    ]

    # Blank query short-circuits without calling client
    assert geocoder.geocode("   ") is None
    assert len(pydantic_client.calls) == 1

    # Dict-like FeatureCollection falling back to properties["name"]
    dict_client = _FakeGeocodingClient(
        {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [127.0731, 37.5503]},
                    "properties": {"name": "세종대학교"},
                }
            ],
        }
    )
    loc2 = TravelTimeGeocoder(client_factory=lambda: dict_client).geocode("세종대학교")
    assert loc2 is not None
    assert loc2.lat == pytest.approx(37.5503)
    assert loc2.lon == pytest.approx(127.0731)
    assert loc2.road_address == "세종대학교"
    assert loc2.jibun_address == ""

    # Empty features returns None
    empty_client = _FakeGeocodingClient(_FakeFC([]))
    assert TravelTimeGeocoder(client_factory=lambda: empty_client).geocode("nowhere") is None

    # Invalid geometry raises GeocodingError
    bad_geom_client = _FakeGeocodingClient(
        _FakeFC([{"type": "Feature", "geometry": {"type": "Point", "coordinates": [127.0]}}])
    )
    with pytest.raises(GeocodingError):
        TravelTimeGeocoder(client_factory=lambda: bad_geom_client).geocode("bad")

    # Client exception raises GeocodingError
    err_client = _FakeGeocodingClient(RuntimeError("rate limit exceeded"))
    with pytest.raises(GeocodingError, match="rate limit exceeded"):
        TravelTimeGeocoder(client_factory=lambda: err_client).geocode("Gangnam Station")


def test_fallback_geocoder_short_circuits_and_falls_back_cleanly() -> None:
    naver_loc = GeocodedLocation(
        query="서울특별시 강남구 테헤란로 152",
        lat=37.5000263,
        lon=127.0365456,
        road_address="서울특별시 강남구 테헤란로 152",
        jibun_address="서울특별시 강남구 역삼동 737",
    )
    poi_loc = GeocodedLocation(
        query="Gangnam Station",
        lat=37.497942,
        lon=127.027621,
        road_address="Gangnam Station, Seoul",
        jibun_address="",
    )

    # Primary hit short-circuits: fallback is never called
    primary_hit = _CountingGeocoder(naver_loc)
    fallback_unused = _CountingGeocoder(poi_loc)
    chained = FallbackGeocoder((primary_hit, fallback_unused))
    assert chained.geocode("서울특별시 강남구 테헤란로 152") == naver_loc
    assert primary_hit.calls == ["서울특별시 강남구 테헤란로 152"]
    assert fallback_unused.calls == []

    # Primary miss falls back to secondary
    primary_miss = _CountingGeocoder(None)
    fallback_hit = _CountingGeocoder(poi_loc)
    chained_fallback = FallbackGeocoder((primary_miss, fallback_hit))
    assert chained_fallback.geocode("  Gangnam Station ") == poi_loc
    assert primary_miss.calls == ["Gangnam Station"]
    assert fallback_hit.calls == ["Gangnam Station"]

    # Both miss -> None
    miss1 = _CountingGeocoder(None)
    miss2 = _CountingGeocoder(None)
    assert FallbackGeocoder((miss1, miss2)).geocode("unknown") is None
    assert miss1.calls == ["unknown"]
    assert miss2.calls == ["unknown"]

    # Blank query does not invoke any geocoder
    unused1 = _CountingGeocoder(naver_loc)
    unused2 = _CountingGeocoder(poi_loc)
    assert FallbackGeocoder((unused1, unused2)).geocode("   ") is None
    assert unused1.calls == []
    assert unused2.calls == []

    # GeocodingError from primary propagates instead of being masked
    class _ErrorGeocoder:
        def geocode(self, query: str) -> GeocodedLocation | None:
            raise GeocodingError(f"auth failed for {query}")

    fallback_after_err = _CountingGeocoder(poi_loc)
    with pytest.raises(GeocodingError, match="auth failed"):
        FallbackGeocoder((_ErrorGeocoder(), fallback_after_err)).geocode("Gangnam Station")
    assert fallback_after_err.calls == []

    # Empty sequence is rejected
    with pytest.raises(ValueError):
        FallbackGeocoder(())


def test_cached_geocoder_caches_fallback_results_across_instances(tmp_path: Path) -> None:
    db_path = tmp_path / "api_cache.sqlite"
    poi_loc = GeocodedLocation(
        query="Gangnam Station",
        lat=37.497942,
        lon=127.027621,
        road_address="Gangnam Station, Seoul",
        jibun_address="",
    )
    primary1 = _CountingGeocoder(None)
    fallback1 = _CountingGeocoder(poi_loc)
    cached1 = CachedGeocoder(
        inner=FallbackGeocoder((primary1, fallback1)),
        cache=SqliteApiCache(db_path),
    )

    first = cached1.geocode("  Gangnam   Station ")
    assert first == poi_loc
    assert primary1.calls == ["Gangnam   Station"]
    assert fallback1.calls == ["Gangnam   Station"]

    # Subsequent normalized query hits SQLite cache without calling either inner geocoder
    primary2 = _CountingGeocoder(None)
    fallback2 = _CountingGeocoder(None)
    cached2 = CachedGeocoder(
        inner=FallbackGeocoder((primary2, fallback2)),
        cache=SqliteApiCache(db_path),
    )
    second = cached2.geocode("gangnam station")
    assert second == poi_loc
    assert primary2.calls == []
    assert fallback2.calls == []



def test_traveltime_adapters_wrap_missing_credentials_and_model_features(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.delenv("TRAVELTIME_APP_ID", raising=False)
    monkeypatch.delenv("TRAVELTIME_API_KEY", raising=False)

    # Instantiation is lazy and does not fail until a lookup is called
    geocoder = TravelTimeGeocoder()
    isochrone = TravelTimeIsochroneProvider()

    with pytest.raises(GeocodingError, match="TRAVELTIME_APP_ID"):
        geocoder.geocode("Gangnam Station")

    with pytest.raises(IsochroneError, match="TRAVELTIME_APP_ID"):
        isochrone.get_isochrone(GeoPoint(lat=37.5, lon=127.03), max_travel_minutes=20)

    # TravelTimeIsochroneProvider accepts Pydantic-like Feature objects inside FeatureCollection
    geom: dict[str, Any] = {
        "type": "Polygon",
        "coordinates": [[[127.0, 37.5], [127.1, 37.5], [127.1, 37.6], [127.0, 37.5]]],
    }

    class _FakeFeature:
        def model_dump(self) -> dict[str, Any]:
            return {"type": "Feature", "geometry": geom}

    class _FakeFC:
        def __init__(self, features: list[Any]) -> None:
            self._features = features

        def model_dump(self) -> dict[str, Any]:
            return {"type": "FeatureCollection", "features": self._features}

    class _FakeClient:
        def __init__(self, response: Any) -> None:
            self._response = response

        def time_map_geojson(self, **_kwargs: Any) -> Any:
            return self._response

    provider = TravelTimeIsochroneProvider(
        client_factory=lambda: _FakeClient(_FakeFC([_FakeFeature()]))
    )
    assert provider.get_isochrone(GeoPoint(lat=37.5, lon=127.03), max_travel_minutes=20) == geom

    bad_provider = TravelTimeIsochroneProvider(client_factory=lambda: _FakeClient("bad-payload"))
    with pytest.raises(IsochroneError, match="FeatureCollection"):
        bad_provider.get_isochrone(GeoPoint(lat=37.5, lon=127.03), max_travel_minutes=20)
