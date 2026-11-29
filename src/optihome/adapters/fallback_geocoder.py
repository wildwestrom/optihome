"""Composite ``Geocoder`` adapter that tries multiple geocoders in priority order."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence

from optihome.domain import GeocodedLocation
from optihome.ports import DiagnosticGeocoder, GeocodeLookupResult, Geocoder


class FallbackGeocoder:
    """``Geocoder`` that delegates through an ordered sequence of geocoders until one matches.

    Only a ``None`` result (no match found) advances to the next geocoder.
    ``GeocodingError`` exceptions propagate immediately so credential, quota, or network
    failures are never silently masked.
    """

    def __init__(
        self,
        geocoders: Sequence[Geocoder],
        *,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        if not geocoders:
            raise ValueError("FallbackGeocoder requires at least one geocoder.")
        self._geocoders: tuple[Geocoder, ...] = tuple(geocoders)
        self._clock = clock

    def geocode_with_diagnostics(self, query: str) -> GeocodeLookupResult:
        """Try each configured geocoder in order and record which provider matched."""
        cleaned = query.strip()
        if not cleaned:
            return GeocodeLookupResult.empty()

        start = self._clock()
        attempted: list[str] = []
        for idx, geocoder in enumerate(self._geocoders):
            role = "primary" if idx == 0 else "fallback"
            provider_label = getattr(geocoder, "provider_name", None) or role
            if isinstance(geocoder, DiagnosticGeocoder):
                inner_res = geocoder.geocode_with_diagnostics(cleaned)
                result = inner_res.location
                matched_provider = inner_res.diagnostics.provider or provider_label
                cache_hit = inner_res.diagnostics.cache_hit
                if inner_res.diagnostics.attempted_providers:
                    attempted.extend(inner_res.diagnostics.attempted_providers)
                else:
                    attempted.append(matched_provider)
            else:
                result = geocoder.geocode(cleaned)
                matched_provider = provider_label
                cache_hit = False
                attempted.append(provider_label)

            if result is not None:
                return GeocodeLookupResult.matched(
                    result,
                    query=cleaned,
                    provider=matched_provider,
                    provider_role=role,
                    cache_hit=cache_hit,
                    duration_ms=max(0.0, (self._clock() - start) * 1000.0),
                    attempted_providers=tuple(attempted),
                )

        return GeocodeLookupResult.not_found(
            query=cleaned,
            duration_ms=max(0.0, (self._clock() - start) * 1000.0),
            attempted_providers=tuple(attempted),
        )

    def geocode(self, query: str) -> GeocodedLocation | None:
        """Try each configured geocoder in order and return the first non-``None`` match."""
        return self.geocode_with_diagnostics(query).location
