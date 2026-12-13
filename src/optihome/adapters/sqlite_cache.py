"""Local SQLite cache and caching decorators for external APIs."""

from __future__ import annotations

import contextlib
import json
import math
import sqlite3
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeGuard

from optihome.domain import (
    AssessmentDiagnostics,
    Candidate,
    Deal,
    GeocodedLocation,
    GeoPoint,
    HousingType,
    IsochroneDiagnostics,
    LiveListing,
    LiveListingDiagnostics,
    LiveListingFetchResult,
    LiveListingsStatus,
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
    DiagnosticLiveListingProvider,
    DiagnosticNeighborhoodAssessor,
    GeocodeLookupResult,
    Geocoder,
    IsochroneLookupResult,
    IsochroneProvider,
    LiveListingLookupResult,
    LiveListingProvider,
    NeighborhoodAssessmentResult,
    NeighborhoodAssessor,
    TravelTimeProvider,
)

DEFAULT_CACHE_PATH = Path(".cache/optihome_api_cache.sqlite")
DEFAULT_LIVE_LISTINGS_TTL_SECONDS: float = 6 * 3600.0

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


def normalize_travel_time_key(
    origin: GeoPoint,
    destination: GeoPoint,
    max_travel_minutes: int,
    transport_mode: TransportMode,
) -> str:
    """Normalize point-to-destination travel time parameters for deterministic cache keys."""
    return canonical_json(
        {
            "origin_lat": round(origin.lat, 5),
            "origin_lon": round(origin.lon, 5),
            "dest_lat": round(destination.lat, 5),
            "dest_lon": round(destination.lon, 5),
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
    filter_crit = {k: v for k, v in crit.items() if k != "sort_criterion"}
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
            **filter_crit,
            "commute_constraints": commutes,
            "min_floor_space_m2": round(min_floor, 2) if min_floor is not None else None,
        },
    }
    return canonical_json(payload)


def normalize_live_listings_key(candidate: Candidate) -> str:
    """Normalize building/location identity into a criteria-independent cache key."""
    cand = serialize_domain(candidate)
    return canonical_json(
        {
            "location_id": cand["location_id"],
            "housing_type": cand["housing_type"],
            "address": normalize_query(cand["address"]),
            "building_name": normalize_query(cand["building_name"] or ""),
        }
    )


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

    def get_entry(self, namespace: str, cache_key: str) -> tuple[Any, str] | None:
        """Return ``(payload, created_at)`` for a cached entry, or ``None`` on a cache miss."""
        with contextlib.closing(self._connect()) as con:
            row = con.execute(
                "SELECT payload_json, created_at FROM api_cache "
                "WHERE namespace = ? AND cache_key = ?",
                (namespace, cache_key),
            ).fetchone()
        if row is None:
            return None
        return json.loads(row[0]), str(row[1])

    def get(self, namespace: str, cache_key: str) -> Any | None:
        """Return the cached JSON-decoded payload, or ``None`` on a cache miss."""
        entry = self.get_entry(namespace, cache_key)
        if entry is None:
            return None
        return entry[0]

    def set(self, namespace: str, cache_key: str, payload: Any) -> str:
        """Insert or replace a JSON-serializable payload and return its ``created_at`` timestamp."""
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
        return now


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
            raw_provider = cached.get("provider")
            return NeighborhoodAssessmentResult(
                assessment=assessment,
                diagnostics=AssessmentDiagnostics(
                    cache_hit=True,
                    outcome=NeighborhoodAssessmentStatus.READY,
                    model=str(raw_model) if raw_model is not None else None,
                    provider=str(raw_provider) if raw_provider is not None else None,
                    duration_ms=self._elapsed_ms(start),
                ),
            )

        if isinstance(self._inner, DiagnosticNeighborhoodAssessor):
            inner_res = self._inner.assess_with_diagnostics(candidate, criteria=criteria)
            result = inner_res.assessment
            inner_diag = inner_res.diagnostics
            model = inner_diag.model
            provider = inner_diag.provider
            raw_text = inner_diag.raw_text
            dropped_fields = inner_diag.dropped_fields
            attempted_models = inner_diag.attempted_models
            fallback_reason = inner_diag.fallback_reason
        else:
            result = self._inner.assess(candidate, criteria=criteria)
            model = getattr(self._inner, "model", None)
            provider = getattr(self._inner, "provider", None)
            raw_text = None
            dropped_fields = ()
            attempted_models = ()
            fallback_reason = None

        if result is not None:
            payload: dict[str, Any] = {
                "summary": result.summary,
                "highlights": list(result.highlights),
                "concerns": list(result.concerns),
            }
            if model is not None:
                payload["model"] = model
            if provider is not None:
                payload["provider"] = provider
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
                provider=provider,
                raw_text=raw_text,
                dropped_fields=dropped_fields,
                duration_ms=self._elapsed_ms(start),
                attempted_models=attempted_models,
                fallback_reason=fallback_reason,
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


def _is_strict_int(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _optional_str(value: Any) -> tuple[bool, str | None]:
    if value is None:
        return True, None
    if isinstance(value, str):
        return True, value
    return False, None


def _deserialize_live_listing(raw: Any) -> LiveListing | None:
    if not isinstance(raw, dict):
        return None
    article_id = raw.get("article_id")
    raw_housing_type = raw.get("housing_type")
    raw_deal = raw.get("deal")
    amount_manwon = raw.get("amount_manwon")
    monthly_rent_manwon = raw.get("monthly_rent_manwon", 0)
    raw_floor_space = raw.get("floor_space_m2")
    floor_info = raw.get("floor_info", "")
    listing_url = raw.get("listing_url", "")

    if (
        not isinstance(article_id, str)
        or not isinstance(raw_housing_type, str)
        or not isinstance(raw_deal, str)
        or not _is_strict_int(amount_manwon)
        or not _is_strict_int(monthly_rent_manwon)
        or not isinstance(floor_info, str)
        or not isinstance(listing_url, str)
    ):
        return None

    if raw_floor_space is None:
        floor_space_m2: float | None = None
    elif isinstance(raw_floor_space, (int, float)) and not isinstance(raw_floor_space, bool):
        floor_space_m2 = float(raw_floor_space)
        if not math.isfinite(floor_space_m2):
            return None
    else:
        return None

    ok_bldg, building_name = _optional_str(raw.get("building_name"))
    ok_complex, complex_id = _optional_str(raw.get("complex_id"))
    ok_broker, broker_office = _optional_str(raw.get("broker_office"))
    ok_feature, feature = _optional_str(raw.get("feature"))
    if not (ok_bldg and ok_complex and ok_broker and ok_feature):
        return None

    try:
        return LiveListing(
            article_id=article_id,
            housing_type=HousingType(raw_housing_type),
            deal=Deal(raw_deal),
            amount_manwon=amount_manwon,
            monthly_rent_manwon=monthly_rent_manwon,
            floor_space_m2=floor_space_m2,
            floor_info=floor_info,
            building_name=building_name,
            complex_id=complex_id,
            listing_url=listing_url,
            broker_office=broker_office,
            feature=feature,
        )
    except ValueError:
        return None


def _deserialize_cached_listings_payload(
    payload: Any,
    created_at: str,
) -> tuple[LiveListingFetchResult, str | None] | None:
    if not isinstance(payload, dict):
        return None
    raw_status = payload.get("status")
    raw_listings = payload.get("listings")
    if not isinstance(raw_status, str) or not isinstance(raw_listings, list):
        return None

    try:
        status = LiveListingsStatus(raw_status)
    except ValueError:
        return None
    if status not in (LiveListingsStatus.READY, LiveListingsStatus.UNAVAILABLE):
        return None

    parsed_listings: list[LiveListing] = []
    for item in raw_listings:
        listing = _deserialize_live_listing(item)
        if listing is None:
            return None
        parsed_listings.append(listing)

    try:
        result = LiveListingFetchResult(
            status=status,
            listings=tuple(parsed_listings),
            fetched_at=created_at,
            cache_hit=True,
        )
    except ValueError:
        return None

    ok_complex, complex_id = _optional_str(payload.get("complex_id"))
    if not ok_complex or not complex_id:
        complex_id = next((item.complex_id for item in parsed_listings if item.complex_id), None)
    return result, complex_id


def _default_utc_now() -> datetime:
    return datetime.now(UTC)


class CachedLiveListingProvider(_CachedAdapter):
    """``LiveListingProvider`` decorator caching unfiltered building listings in ``SqliteApiCache``."""

    NAMESPACE = "live_listings"

    def __init__(
        self,
        inner: LiveListingProvider,
        cache: SqliteApiCache,
        *,
        ttl_seconds: float | None = DEFAULT_LIVE_LISTINGS_TTL_SECONDS,
        clock: Callable[[], float] = time.perf_counter,
        now_fn: Callable[[], datetime] = _default_utc_now,
    ) -> None:
        super().__init__(cache, clock=clock)
        if ttl_seconds is not None and ttl_seconds < 0:
            raise ValueError("ttl_seconds must be non-negative or None.")
        self._inner = inner
        self._ttl_seconds = ttl_seconds
        self._now_fn = now_fn

    def _is_expired(self, created_at: str) -> bool:
        if self._ttl_seconds is None:
            return False
        try:
            created_dt = datetime.fromisoformat(created_at)
        except ValueError:
            return True
        if created_dt.tzinfo is None:
            created_dt = created_dt.replace(tzinfo=UTC)
        age_seconds = (self._now_fn() - created_dt).total_seconds()
        return age_seconds > self._ttl_seconds

    def _read_cached_entry(
        self,
        key: str,
    ) -> tuple[LiveListingFetchResult, str | None] | None:
        try:
            entry = self._cache.get_entry(self.NAMESPACE, key)
        except json.JSONDecodeError:
            return None
        if entry is None:
            return None
        payload, created_at = entry
        if self._is_expired(created_at):
            return None
        return _deserialize_cached_listings_payload(payload, created_at)

    def get_cached_listings(self, candidate: Candidate) -> LiveListingFetchResult | None:
        """Return cached unfiltered listings for ``candidate`` without invoking ``inner``."""
        key = normalize_live_listings_key(candidate)
        cached = self._read_cached_entry(key)
        if cached is None:
            return None
        return cached[0]

    def fetch_listings_with_diagnostics(
        self,
        candidate: Candidate,
        *,
        force_refresh: bool = False,
    ) -> LiveListingLookupResult:
        """Return cached building listings or invoke ``inner`` on miss / ``force_refresh``."""
        start = self._clock()
        key = normalize_live_listings_key(candidate)

        if not force_refresh:
            cached = self._read_cached_entry(key)
            if cached is not None:
                cached_result, cached_complex_id = cached
                return LiveListingLookupResult(
                    result=cached_result,
                    diagnostics=LiveListingDiagnostics(
                        cache_hit=True,
                        outcome=cached_result.status,
                        force_refresh=False,
                        total_fetched_count=len(cached_result.listings),
                        complex_id=cached_complex_id,
                        fetched_at=cached_result.fetched_at,
                        duration_ms=self._elapsed_ms(start),
                    ),
                )

        if isinstance(self._inner, DiagnosticLiveListingProvider):
            inner_res = self._inner.fetch_listings_with_diagnostics(
                candidate,
                force_refresh=force_refresh,
            )
            inner_result = inner_res.result
            complex_id = inner_res.diagnostics.complex_id
        else:
            inner_result = self._inner.fetch_listings(
                candidate,
                force_refresh=force_refresh,
            )
            complex_id = None

        if not complex_id:
            complex_id = next(
                (item.complex_id for item in inner_result.listings if item.complex_id),
                None,
            )

        payload: dict[str, Any] = {
            "status": inner_result.status.value,
            "listings": [serialize_domain(item) for item in inner_result.listings],
        }
        if complex_id is not None:
            payload["complex_id"] = complex_id
        fetched_at = self._cache.set(self.NAMESPACE, key, payload)

        fresh_result = LiveListingFetchResult(
            status=inner_result.status,
            listings=inner_result.listings,
            fetched_at=fetched_at,
            cache_hit=False,
        )
        return LiveListingLookupResult(
            result=fresh_result,
            diagnostics=LiveListingDiagnostics(
                cache_hit=False,
                outcome=fresh_result.status,
                force_refresh=force_refresh,
                total_fetched_count=len(fresh_result.listings),
                complex_id=complex_id,
                fetched_at=fetched_at,
                duration_ms=self._elapsed_ms(start),
            ),
        )

    def fetch_listings(
        self,
        candidate: Candidate,
        *,
        force_refresh: bool = False,
    ) -> LiveListingFetchResult:
        """Return cached unfiltered listings for ``candidate`` or invoke ``inner``."""
        return self.fetch_listings_with_diagnostics(
            candidate,
            force_refresh=force_refresh,
        ).result

    def close(self) -> None:
        """Close the wrapped ``LiveListingProvider`` if it owns closeable resources."""
        close_fn = getattr(self._inner, "close", None)
        if callable(close_fn):
            close_fn()


class CachedTravelTimeProvider(_CachedAdapter):
    """``TravelTimeProvider`` decorator caching per-(origin, destination, mode) durations."""

    NAMESPACE = "travel_time"

    def __init__(
        self,
        inner: TravelTimeProvider,
        cache: SqliteApiCache,
        *,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        super().__init__(cache, clock=clock)
        self._inner = inner

    def get_travel_minutes(
        self,
        *,
        origins: Mapping[int, GeoPoint],
        destination: GeoPoint,
        max_travel_minutes: int,
        transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT,
    ) -> dict[int, int | None]:
        """Return cached durations where available and batch-fetch only uncached origins."""
        if not origins:
            return {}

        results: dict[int, int | None] = {}
        missing_origins: dict[int, GeoPoint] = {}
        keys_by_loc: dict[int, str] = {}

        for loc_id, pt in origins.items():
            key = normalize_travel_time_key(pt, destination, max_travel_minutes, transport_mode)
            keys_by_loc[loc_id] = key
            cached = self._cache.get(self.NAMESPACE, key)
            if isinstance(cached, dict) and "travel_minutes" in cached:
                val = cached["travel_minutes"]
                if val is None or _is_strict_int(val):
                    results[loc_id] = val
                    continue
            missing_origins[loc_id] = pt

        if missing_origins:
            fetched = self._inner.get_travel_minutes(
                origins=missing_origins,
                destination=destination,
                max_travel_minutes=max_travel_minutes,
                transport_mode=transport_mode,
            )
            for loc_id in missing_origins:
                minutes = fetched.get(loc_id)
                self._cache.set(
                    self.NAMESPACE,
                    keys_by_loc[loc_id],
                    {"travel_minutes": int(minutes) if minutes is not None else None},
                )
                results[loc_id] = int(minutes) if minutes is not None else None

        return results
