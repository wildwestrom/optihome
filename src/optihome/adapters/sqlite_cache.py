"""Local SQLite cache and caching decorators for external geocoding and isochrone APIs."""

from __future__ import annotations

import contextlib
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from optihome.domain import GeocodedLocation, GeoPoint, TransportMode
from optihome.ports import Geocoder, IsochroneProvider

DEFAULT_CACHE_PATH = Path(".cache/optihome_api_cache.sqlite")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS api_cache (
    namespace TEXT NOT NULL,
    cache_key TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (namespace, cache_key)
);
"""


def normalize_query(text: str) -> str:
    """Normalize a free-text geocoding query for deterministic cache keys."""
    return " ".join(text.strip().split()).casefold()


def normalize_isochrone_key(
    point: GeoPoint,
    max_travel_minutes: int,
    transport_mode: TransportMode,
) -> str:
    """Normalize isochrone request parameters for deterministic cache keys."""
    payload = {
        "lat": round(point.lat, 5),
        "lon": round(point.lon, 5),
        "max_travel_minutes": int(max_travel_minutes),
        "transport_mode": transport_mode.value,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


class SqliteApiCache:
    """Simple persistent SQLite JSON key-value cache keyed by (namespace, cache_key)."""

    def __init__(self, db_path: str | Path = DEFAULT_CACHE_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.closing(self._connect()) as con:
            con.executescript(_SCHEMA)
            con.commit()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db_path, timeout=10.0)
        con.execute("PRAGMA journal_mode=WAL;")
        return con

    def get(self, namespace: str, cache_key: str) -> Any | None:
        """Return the cached JSON-decoded payload, or ``None`` on a cache miss."""
        with contextlib.closing(self._connect()) as con:
            row = con.execute(
                "SELECT payload_json FROM api_cache WHERE namespace = ? AND cache_key = ?",
                (namespace, cache_key),
            ).fetchone()
        if row is None:
            return None
        return json.loads(row[0])

    def set(self, namespace: str, cache_key: str, payload: Any) -> None:
        """Insert or replace a JSON-serializable payload under (namespace, cache_key)."""
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        now = datetime.now(UTC).isoformat()
        with contextlib.closing(self._connect()) as con:
            con.execute(
                """
                INSERT INTO api_cache (namespace, cache_key, payload_json, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(namespace, cache_key)
                DO UPDATE SET payload_json = excluded.payload_json,
                              created_at = excluded.created_at
                """,
                (namespace, cache_key, encoded, now),
            )
            con.commit()


class CachedGeocoder:
    """``Geocoder`` decorator that caches resolved results in ``SqliteApiCache``."""

    NAMESPACE = "geocode"

    def __init__(self, inner: Geocoder, cache: SqliteApiCache) -> None:
        self._inner = inner
        self._cache = cache

    def geocode(self, query: str) -> GeocodedLocation | None:
        """Return cached ``GeocodedLocation`` for normalized ``query``, or call ``inner``."""
        key = normalize_query(query)
        if not key:
            return None
        cached = self._cache.get(self.NAMESPACE, key)
        if isinstance(cached, dict):
            return GeocodedLocation(
                query=str(cached["query"]),
                lat=float(cached["lat"]),
                lon=float(cached["lon"]),
                road_address=str(cached.get("road_address", "")),
                jibun_address=str(cached.get("jibun_address", "")),
            )

        result = self._inner.geocode(query)
        if result is not None:
            self._cache.set(
                self.NAMESPACE,
                key,
                {
                    "query": result.query,
                    "lat": result.lat,
                    "lon": result.lon,
                    "road_address": result.road_address,
                    "jibun_address": result.jibun_address,
                },
            )
        return result


class CachedIsochroneProvider:
    """``IsochroneProvider`` decorator that caches GeoJSON geometries in ``SqliteApiCache``."""

    NAMESPACE = "isochrone"

    def __init__(self, inner: IsochroneProvider, cache: SqliteApiCache) -> None:
        self._inner = inner
        self._cache = cache

    def get_isochrone(
        self,
        point: GeoPoint,
        max_travel_minutes: int,
        transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT,
    ) -> dict[str, Any]:
        """Return cached GeoJSON geometry for normalized params, or call ``inner``."""
        key = normalize_isochrone_key(point, max_travel_minutes, transport_mode)
        cached = self._cache.get(self.NAMESPACE, key)
        if isinstance(cached, dict):
            return cached

        geometry = self._inner.get_isochrone(
            point=point,
            max_travel_minutes=max_travel_minutes,
            transport_mode=transport_mode,
        )
        self._cache.set(self.NAMESPACE, key, geometry)
        return geometry
