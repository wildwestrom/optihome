"""Port interface for fetching active real-estate listings for a selected Candidate."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from optihome.domain import (
    Candidate,
    LiveListingDiagnostics,
    LiveListingFetchResult,
)


class LiveListingError(RuntimeError):
    """Raised when a live listing provider fails to fetch or parse listings."""

    def __init__(
        self,
        message: str,
        *,
        diagnostics: LiveListingDiagnostics | None = None,
    ) -> None:
        super().__init__(message)
        self.diagnostics = diagnostics


@dataclass(frozen=True, slots=True)
class LiveListingLookupResult:
    """Live listing fetch result paired with cache and scrape diagnostics."""

    result: LiveListingFetchResult
    diagnostics: LiveListingDiagnostics


class LiveListingProvider(Protocol):
    """Port for fetching active real-estate listings for a selected ``Candidate``."""

    def fetch_listings(
        self,
        candidate: Candidate,
        *,
        force_refresh: bool = False,
    ) -> LiveListingFetchResult:
        """Fetch all active listings for ``candidate``'s building."""
        ...

    def get_cached_listings(
        self,
        candidate: Candidate,
    ) -> LiveListingFetchResult | None:
        """Return previously cached listings for ``candidate`` without scraping, or ``None``."""
        ...


@runtime_checkable
class DiagnosticLiveListingProvider(Protocol):
    """Extended ``LiveListingProvider`` seam exposing cache and scrape diagnostics."""

    def fetch_listings_with_diagnostics(
        self,
        candidate: Candidate,
        *,
        force_refresh: bool = False,
    ) -> LiveListingLookupResult:
        """Fetch active listings for ``candidate`` alongside diagnostic metadata."""
        ...
