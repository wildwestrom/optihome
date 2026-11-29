"""Port interface for geocoding destination queries into WGS84 coordinates."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, Self, runtime_checkable

from optihome.domain import GeocodeDiagnostics, GeocodedLocation


class GeocodingError(RuntimeError):
    """Raised when the geocoding backend fails due to configuration or transport errors."""


@dataclass(frozen=True, slots=True)
class GeocodeLookupResult:
    """Geocoded coordinate paired with provider and cache-hit diagnostics."""

    location: GeocodedLocation | None
    diagnostics: GeocodeDiagnostics

    @classmethod
    def empty(cls) -> Self:
        """Return a blank-query lookup result with zeroed provider diagnostics."""
        return cls(
            location=None,
            diagnostics=GeocodeDiagnostics(
                query="",
                provider=None,
                provider_role=None,
                cache_hit=False,
                found=False,
            ),
        )

    @classmethod
    def not_found(
        cls,
        *,
        query: str,
        duration_ms: float = 0.0,
        attempted_providers: tuple[str, ...] = (),
    ) -> Self:
        """Return a missed lookup result for a non-empty query."""
        return cls(
            location=None,
            diagnostics=GeocodeDiagnostics(
                query=query,
                provider=None,
                provider_role=None,
                cache_hit=False,
                found=False,
                duration_ms=duration_ms,
                attempted_providers=attempted_providers,
            ),
        )

    @classmethod
    def matched(
        cls,
        location: GeocodedLocation,
        *,
        query: str,
        provider: str | None,
        provider_role: str | None,
        cache_hit: bool = False,
        duration_ms: float = 0.0,
        attempted_providers: tuple[str, ...] = (),
    ) -> Self:
        """Return a matched lookup result with full coordinate and provider metadata."""
        return cls(
            location=location,
            diagnostics=GeocodeDiagnostics(
                query=query,
                provider=provider,
                provider_role=provider_role,
                cache_hit=cache_hit,
                found=True,
                lat=location.lat,
                lon=location.lon,
                duration_ms=duration_ms,
                attempted_providers=attempted_providers,
            ),
        )


class Geocoder(Protocol):
    """Interface for resolving a free-text destination address into a coordinate."""

    def geocode(self, query: str) -> GeocodedLocation | None:
        """Geocode ``query`` and return the best match, or ``None`` if not found."""
        ...


@runtime_checkable
class DiagnosticGeocoder(Protocol):
    """Extended ``Geocoder`` seam exposing provider and cache diagnostics."""

    def geocode_with_diagnostics(self, query: str) -> GeocodeLookupResult:
        """Geocode ``query`` and return both the match and diagnostic metadata."""
        ...
