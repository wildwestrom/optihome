"""Naver Cloud Platform Maps Geocoding adapter implementing the ``Geocoder`` port."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from dotenv import load_dotenv

from optihome.domain import GeocodedLocation
from optihome.ports import GeocodingError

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

    def __init__(
        self,
        client_id: str | None = None,
        client_secret: str | None = None,
        *,
        http_get: HttpGetJson | None = None,
    ) -> None:
        if client_id is None or client_secret is None:
            load_dotenv()
        self._client_id = (
            client_id if client_id is not None else os.environ.get("X-NCP-APIGW-API-KEY-ID", "")
        )
        self._client_secret = (
            client_secret
            if client_secret is not None
            else os.environ.get("X-NCP-APIGW-API-KEY", "")
        )
        self._http_get = http_get or _default_http_get

    def geocode(self, query: str) -> GeocodedLocation | None:
        """Geocode ``query`` via Naver Geocoder, returning ``None`` if no address matches."""
        cleaned = query.strip()
        if not cleaned:
            return None
        if not self._client_id or not self._client_secret:
            raise GeocodingError(
                "Missing Naver Geocoder credentials "
                "(X-NCP-APIGW-API-KEY-ID / X-NCP-APIGW-API-KEY)."
            )

        url = f"{NAVER_GEOCODE_URL}?{urllib.parse.urlencode({'query': cleaned})}"
        headers = {
            "x-ncp-apigw-api-key-id": self._client_id,
            "x-ncp-apigw-api-key": self._client_secret,
            "Accept": "application/json",
        }
        payload = self._http_get(url, headers)
        status = payload.get("status")
        if status not in (None, "OK"):
            msg = payload.get("errorMessage") or status
            raise GeocodingError(f"Naver Geocoder error: {msg}")

        addresses = payload.get("addresses") or []
        if not addresses:
            return None

        first = addresses[0]
        try:
            lon = float(first["x"])
            lat = float(first["y"])
        except (KeyError, TypeError, ValueError) as exc:
            raise GeocodingError("Naver Geocoder response missing coordinates") from exc

        return GeocodedLocation(
            query=cleaned,
            lat=lat,
            lon=lon,
            road_address=str(first.get("roadAddress") or ""),
            jibun_address=str(first.get("jibunAddress") or ""),
        )
