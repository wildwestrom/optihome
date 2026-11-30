"""Local SQLite cache and caching decorators for external APIs."""

from __future__ import annotations

import contextlib
import json
import sqlite3
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from optihome.domain import (
    AssessmentDiagnostics,
    Candidate,
    GeocodedLocation,
    GeoPoint,
    IsochroneDiagnostics,
    NeighborhoodAssessment,
    NeighborhoodAssessmentStatus,
    SearchCriteria,
    TransportMode,
    canonical_json,
    serialize_domain,
    summarize_geojson,
)
from optihome.ports import (
    DiagnosticGeocoder,
    DiagnosticIsochroneProvider,
    DiagnosticNeighborhoodAssessor,
    GeocodeLookupResult,
    Geocoder,
    IsochroneLookupResult,
    IsochroneProvider,
    NeighborhoodAssessmentResult,
    NeighborhoodAssessor,
)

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
    return canonical_json(
        {
            "lat": round(point.lat, 5),
            "lon": round(point.lon, 5),
            "max_travel_minutes": int(max_travel_minutes),
            "transport_mode": transport_mode,
        }
    )


def normalize_neighborhood_key(
    candidate: Candidate,
    criteria: SearchCriteria,
) -> str:
    """Normalize candidate identity and active criteria into a deterministic cache key."""
    cand = serialize_domain(candidate)
    crit = serialize_domain(criteria)
    commutes = sorted(
        (
            {
                **c,
                "label": normalize_query(c["label"]),
                "destination_query": normalize_query(c["destination_query"]),
            }
            for c in crit["commute_constraints"]
        ),
        key=lambda c: (
            c["priority"],
            c["label"],
            c["destination_query"],
            c["max_travel_minutes"],
            c["transport_mode"],
        ),
    )
    min_floor = crit["min_floor_space_m2"]
    payload = {
        "candidate": {
            "location_id": cand["location_id"],
            "housing_type": cand["housing_type"],
            "deal": cand["deal"],
            "geocoding_precision": cand["geocoding_precision"],
            "address": normalize_query(cand["address"]),
            "building_name": normalize_query(cand["building_name"] or ""),
        },
        "criteria": {
            **crit,
            "commute_constraints": commutes,
            "min_floor_space_m2": round(min_floor, 2) if min_floor is not None else None,
        },
    }
    return canonical_json(payload)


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

    def __init__(
        self,
        cache: SqliteApiCache,
        *,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._cache = cache
        self._clock = clock

    @property
    def cache(self) -> SqliteApiCache:
        """Return the underlying shared ``SqliteApiCache`` instance."""
        return self._cache

    def _elapsed_ms(self, start: float) -> float:
        return max(0.0, (self._clock() - start) * 1000.0)


class CachedGeocoder(_CachedAdapter):
    """``Geocoder`` decorator that caches resolved results in ``SqliteApiCache``."""

    NAMESPACE = "geocode"

    def __init__(
        self,
        inner: Geocoder,
        cache: SqliteApiCache,
        *,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        super().__init__(cache, clock=clock)
        self._inner = inner

    def geocode_with_diagnostics(self, query: str) -> GeocodeLookupResult:
        """Return cached ``GeocodedLocation`` or delegate to ``inner``, preserving diagnostics."""
        cleaned = query.strip()
        key = normalize_query(query)
        if not key:
            return GeocodeLookupResult.empty()

        start = self._clock()
        cached = self._cache.get(self.NAMESPACE, key)
        if isinstance(cached, dict):
            loc = GeocodedLocation(
                query=str(cached["query"]),
                lat=float(cached["lat"]),
                lon=float(cached["lon"]),
                road_address=str(cached.get("road_address", "")),
                jibun_address=str(cached.get("jibun_address", "")),
            )
            raw_provider = cached.get("provider")
            raw_role = cached.get("provider_role")
            return GeocodeLookupResult.matched(
                loc,
                query=cleaned,
                provider=str(raw_provider) if raw_provider is not None else None,
                provider_role=str(raw_role) if raw_role is not None else None,
                cache_hit=True,
                duration_ms=self._elapsed_ms(start),
            )

        if isinstance(self._inner, DiagnosticGeocoder):
            inner_res = self._inner.geocode_with_diagnostics(query)
            result = inner_res.location
            inner_diag = inner_res.diagnostics
            provider = inner_diag.provider
            provider_role = inner_diag.provider_role
            attempted = inner_diag.attempted_providers
        else:
            result = self._inner.geocode(query)
            fallback_name = getattr(self._inner, "provider_name", None)
            provider = str(fallback_name) if (result is not None and fallback_name) else None
            provider_role = "primary" if result is not None and provider is not None else None
            attempted = (str(fallback_name),) if fallback_name else ()

        duration_ms = self._elapsed_ms(start)
        if result is None:
            return GeocodeLookupResult.not_found(
                query=cleaned,
                duration_ms=duration_ms,
                attempted_providers=attempted,
            )

        self._cache.set(
            self.NAMESPACE,
            key,
            {
                "query": result.query,
                "lat": result.lat,
                "lon": result.lon,
                "road_address": result.road_address,
                "jibun_address": result.jibun_address,
                "provider": provider,
                "provider_role": provider_role,
            },
        )
        return GeocodeLookupResult.matched(
            result,
            query=cleaned,
            provider=provider,
            provider_role=provider_role,
            cache_hit=False,
            duration_ms=duration_ms,
            attempted_providers=attempted,
        )

    def geocode(self, query: str) -> GeocodedLocation | None:
        """Return cached ``GeocodedLocation`` for normalized ``query``, or call ``inner``."""
        return self.geocode_with_diagnostics(query).location


class CachedIsochroneProvider(_CachedAdapter):
    """``IsochroneProvider`` decorator that caches GeoJSON geometries in ``SqliteApiCache``."""

    NAMESPACE = "isochrone"

    def __init__(
        self,
        inner: IsochroneProvider,
        cache: SqliteApiCache,
        *,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        super().__init__(cache, clock=clock)
        self._inner = inner

    def get_isochrone_with_diagnostics(
        self,
        point: GeoPoint,
        max_travel_minutes: int,
        transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT,
    ) -> IsochroneLookupResult:
        """Return cached GeoJSON geometry or call ``inner``, exposing cache and geometry metrics."""
        start = self._clock()
        key = normalize_isochrone_key(point, max_travel_minutes, transport_mode)
        cached = self._cache.get(self.NAMESPACE, key)
        if isinstance(cached, dict):
            return IsochroneLookupResult(
                geometry=cached,
                diagnostics=IsochroneDiagnostics(
                    destination_label="",
                    destination_query="",
                    max_travel_minutes=int(max_travel_minutes),
                    transport_mode=transport_mode,
                    cache_hit=True,
                    geometry_summary=summarize_geojson(cached),
                    duration_ms=self._elapsed_ms(start),
                ),
            )

        if isinstance(self._inner, DiagnosticIsochroneProvider):
            inner_res = self._inner.get_isochrone_with_diagnostics(
                point=point,
                max_travel_minutes=max_travel_minutes,
                transport_mode=transport_mode,
            )
            geometry = inner_res.geometry
            summary = inner_res.diagnostics.geometry_summary
        else:
            geometry = self._inner.get_isochrone(
                point=point,
                max_travel_minutes=max_travel_minutes,
                transport_mode=transport_mode,
            )
            summary = summarize_geojson(geometry)

        self._cache.set(self.NAMESPACE, key, geometry)
        return IsochroneLookupResult(
            geometry=geometry,
            diagnostics=IsochroneDiagnostics(
                destination_label="",
                destination_query="",
                max_travel_minutes=int(max_travel_minutes),
                transport_mode=transport_mode,
                cache_hit=False,
                geometry_summary=summary,
                duration_ms=self._elapsed_ms(start),
            ),
        )

    def get_isochrone(
        self,
        point: GeoPoint,
        max_travel_minutes: int,
        transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT,
    ) -> dict[str, Any]:
        """Return cached GeoJSON geometry for normalized params, or call ``inner``."""
        return self.get_isochrone_with_diagnostics(
            point=point,
            max_travel_minutes=max_travel_minutes,
            transport_mode=transport_mode,
        ).geometry


class CachedNeighborhoodAssessor(_CachedAdapter):
    """``NeighborhoodAssessor`` decorator that caches assessments in ``SqliteApiCache``."""

    NAMESPACE = "neighborhood_assessment"

    def __init__(
        self,
        inner: NeighborhoodAssessor,
        cache: SqliteApiCache,
        *,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        super().__init__(cache, clock=clock)
        self._inner = inner

    @property
    def model(self) -> str | None:
        """Return the underlying assessor's model identifier, if exposed."""
        model = getattr(self._inner, "model", None)
        return str(model) if model is not None else None

    def assess_with_diagnostics(
        self,
        candidate: Candidate,
        *,
        criteria: SearchCriteria,
    ) -> NeighborhoodAssessmentResult:
        """Return cached ``NeighborhoodAssessment`` or call ``inner``, preserving diagnostics."""
        start = self._clock()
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
            assessment = NeighborhoodAssessment(
                summary=cached["summary"],
                highlights=highlights,
                concerns=concerns,
            )
            raw_model = cached.get("model")
            return NeighborhoodAssessmentResult(
                assessment=assessment,
                diagnostics=AssessmentDiagnostics(
                    cache_hit=True,
                    outcome=NeighborhoodAssessmentStatus.READY,
                    model=str(raw_model) if raw_model is not None else None,
                    duration_ms=self._elapsed_ms(start),
                ),
            )

        if isinstance(self._inner, DiagnosticNeighborhoodAssessor):
            inner_res = self._inner.assess_with_diagnostics(candidate, criteria=criteria)
            result = inner_res.assessment
            inner_diag = inner_res.diagnostics
            model = inner_diag.model
            raw_text = inner_diag.raw_text
            dropped_fields = inner_diag.dropped_fields
        else:
            result = self._inner.assess(candidate, criteria=criteria)
            model = getattr(self._inner, "model", None)
            raw_text = None
            dropped_fields = ()

        if result is not None:
            payload: dict[str, Any] = {
                "summary": result.summary,
                "highlights": list(result.highlights),
                "concerns": list(result.concerns),
            }
            if model is not None:
                payload["model"] = model
            self._cache.set(self.NAMESPACE, key, payload)
        return NeighborhoodAssessmentResult(
            assessment=result,
            diagnostics=AssessmentDiagnostics(
                cache_hit=False,
                outcome=(
                    NeighborhoodAssessmentStatus.READY
                    if result is not None
                    else NeighborhoodAssessmentStatus.UNAVAILABLE
                ),
                model=model,
                raw_text=raw_text,
                dropped_fields=dropped_fields,
                duration_ms=self._elapsed_ms(start),
            ),
        )

    def assess(
        self,
        candidate: Candidate,
        *,
        criteria: SearchCriteria,
    ) -> NeighborhoodAssessment | None:
        """Return cached ``NeighborhoodAssessment`` for ``(candidate, criteria)``, or call ``inner``."""
        return self.assess_with_diagnostics(candidate, criteria=criteria).assessment
