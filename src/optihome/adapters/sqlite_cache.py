"""Local SQLite cache and caching decorators for external APIs."""

from __future__ import annotations

import contextlib
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from optihome.domain import (
    Candidate,
    GeocodedLocation,
    GeoPoint,
    NeighborhoodAssessment,
    SearchCriteria,
    TransportMode,
)
from optihome.ports import Geocoder, IsochroneProvider, NeighborhoodAssessor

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


def normalize_neighborhood_key(
    candidate: Candidate,
    criteria: SearchCriteria,
) -> str:
    """Normalize candidate identity and active criteria into a deterministic cache key."""
    commutes = sorted(
        (
            normalize_query(c.label),
            normalize_query(c.destination_query),
            int(c.max_travel_minutes),
            c.priority.value,
            c.transport_mode.value,
        )
        for c in criteria.commute_constraints
    )
    payload = {
        "candidate": {
            "location_id": int(candidate.location_id),
            "housing_type": candidate.housing_type.value,
            "deal": candidate.deal.value,
            "precision": candidate.precision.value,
            "address": normalize_query(candidate.address),
            "building_name": normalize_query(candidate.building_name or ""),
        },
        "criteria": {
            "commutes": commutes,
            "budget": {
                "max_sale": criteria.budget.max_sale,
                "max_deposit": criteria.budget.max_deposit,
                "max_monthly_rent": criteria.budget.max_monthly_rent,
            },
            "housing_types": sorted(h.value for h in criteria.housing_types)
            if criteria.housing_types is not None
            else None,
            "deals": sorted(d.value for d in criteria.deals)
            if criteria.deals is not None
            else None,
            "min_floor_space": round(criteria.min_floor_space, 2)
            if criteria.min_floor_space is not None
            else None,
        },
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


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


class _CachedAdapter:
    """Shared base for decorators backed by a ``SqliteApiCache``."""

    def __init__(self, cache: SqliteApiCache) -> None:
        self._cache = cache

    @property
    def cache(self) -> SqliteApiCache:
        """Return the underlying shared ``SqliteApiCache`` instance."""
        return self._cache


class CachedGeocoder(_CachedAdapter):
    """``Geocoder`` decorator that caches resolved results in ``SqliteApiCache``."""

    NAMESPACE = "geocode"

    def __init__(self, inner: Geocoder, cache: SqliteApiCache) -> None:
        super().__init__(cache)
        self._inner = inner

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


class CachedIsochroneProvider(_CachedAdapter):
    """``IsochroneProvider`` decorator that caches GeoJSON geometries in ``SqliteApiCache``."""

    NAMESPACE = "isochrone"

    def __init__(self, inner: IsochroneProvider, cache: SqliteApiCache) -> None:
        super().__init__(cache)
        self._inner = inner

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


class CachedNeighborhoodAssessor(_CachedAdapter):
    """``NeighborhoodAssessor`` decorator that caches assessments in ``SqliteApiCache``."""

    NAMESPACE = "neighborhood_assessment"

    def __init__(self, inner: NeighborhoodAssessor, cache: SqliteApiCache) -> None:
        super().__init__(cache)
        self._inner = inner

    def assess(
        self,
        candidate: Candidate,
        *,
        criteria: SearchCriteria,
    ) -> NeighborhoodAssessment | None:
        """Return cached ``NeighborhoodAssessment`` for ``(candidate, criteria)``, or call ``inner``."""
        key = normalize_neighborhood_key(candidate, criteria)
        cached = self._cache.get(self.NAMESPACE, key)
        if isinstance(cached, dict) and isinstance(cached.get("summary"), str):
            raw_highlights = cached.get("highlights", ())
            raw_concerns = cached.get("concerns", ())
            highlights = (
                tuple(str(item) for item in raw_highlights)
                if isinstance(raw_highlights, list)
                else ()
            )
            concerns = (
                tuple(str(item) for item in raw_concerns)
                if isinstance(raw_concerns, list)
                else ()
            )
            return NeighborhoodAssessment(
                summary=cached["summary"],
                highlights=highlights,
                concerns=concerns,
            )

        result = self._inner.assess(candidate, criteria=criteria)
        if result is not None:
            self._cache.set(
                self.NAMESPACE,
                key,
                {
                    "summary": result.summary,
                    "highlights": list(result.highlights),
                    "concerns": list(result.concerns),
                },
            )
        return result
