"""Naver Cloud Platform Maps Geocoding adapter implementing the ``Geocoder`` port."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from optihome.adapters import _env
from optihome.domain import GeocodedLocation
from optihome.ports import GeocodeLookupResult, GeocodingError

NAVER_GEOCODE_URL = "https://maps.apigw.ntruss.com/map-geocode/v2/geocode"

HttpGetJson = Callable[[str, dict[str, str]], dict[str, Any]]


def _default_http_get(url: str, headers: dict[str, str]) -> dict[str, Any]:
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raise GeocodingError(f"Naver Geocoder HTTP {exc.code}: {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise GeocodingError(f"Naver Geocoder request failed: {exc.reason}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise GeocodingError("Naver Geocoder returned invalid JSON") from exc
    if not isinstance(data, dict):
        raise GeocodingError("Naver Geocoder returned unexpected response structure")
    return data


class NaverGeocoder:
    """``Geocoder`` backed by Naver Cloud Platform Maps Geocoding API."""

    provider_name = "naver"

    def __init__(
        self,
        client_id: str | None = None,
        client_secret: str | None = None,
        *,
        http_get: HttpGetJson | None = None,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._explicit_client_id = client_id
        self._explicit_client_secret = client_secret
        self._http_get = http_get or _default_http_get
        self._clock = clock

    def geocode_with_diagnostics(self, query: str) -> GeocodeLookupResult:
        """Geocode ``query`` via Naver Geocoder and return provider diagnostics."""
        cleaned = query.strip()
        if not cleaned:
            return GeocodeLookupResult.empty()

        start = self._clock()
        client_id, client_secret = _env.resolve_env_values(
            ("X-NCP-APIGW-API-KEY-ID", self._explicit_client_id),
            ("X-NCP-APIGW-API-KEY", self._explicit_client_secret),
        )
        if not client_id or not client_secret:
            raise GeocodingError(
                "Missing Naver Geocoder credentials "
                "(X-NCP-APIGW-API-KEY-ID / X-NCP-APIGW-API-KEY)."
            )

        url = f"{NAVER_GEOCODE_URL}?{urllib.parse.urlencode({'query': cleaned})}"
        headers = {
            "x-ncp-apigw-api-key-id": client_id,
            "x-ncp-apigw-api-key": client_secret,
            "Accept": "application/json",
        }
        payload = self._http_get(url, headers)
        status = payload.get("status")
        if status not in (None, "OK"):
            msg = payload.get("errorMessage") or status
            raise GeocodingError(f"Naver Geocoder error: {msg}")

        addresses = payload.get("addresses") or []
        duration_ms = max(0.0, (self._clock() - start) * 1000.0)
        if not addresses:
            return GeocodeLookupResult.not_found(
                query=cleaned,
                duration_ms=duration_ms,
                attempted_providers=(self.provider_name,),
            )

        first = addresses[0]
        try:
            lon = float(first["x"])
            lat = float(first["y"])
        except (KeyError, TypeError, ValueError) as exc:
            raise GeocodingError("Naver Geocoder response missing coordinates") from exc

        location = GeocodedLocation(
            query=cleaned,
            lat=lat,
            lon=lon,
            road_address=str(first.get("roadAddress") or ""),
            jibun_address=str(first.get("jibunAddress") or ""),
        )
        return GeocodeLookupResult.matched(
            location,
            query=cleaned,
            provider=self.provider_name,
            provider_role="primary",
            cache_hit=False,
            duration_ms=duration_ms,
            attempted_providers=(self.provider_name,),
        )

    def geocode(self, query: str) -> GeocodedLocation | None:
        """Geocode ``query`` via Naver Geocoder, returning ``None`` if no address matches."""
        return self.geocode_with_diagnostics(query).location
