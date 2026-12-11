"""Naver Land live listing provider backed by headless Playwright and ``fin.land`` APIs."""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime
from types import TracebackType
from typing import Self

from optihome.adapters.naver_land.browser import FinApiTransport, FinLandBrowserSession
from optihome.adapters.naver_land.contract import (
    FRONT_API_BOUNDED_COMPLEXES,
    FRONT_API_COMPLEX_ARTICLE_LIST,
    FRONT_API_VILLA_ARTICLE_LIST,
    build_article_list_body,
    build_bounded_complexes_body,
)
from optihome.adapters.naver_land.parser import (
    NaverComplexMarker,
    parse_article_list,
    parse_bounded_complexes,
    select_matching_complex,
)
from optihome.domain import (
    Candidate,
    ErrorDiagnostics,
    HousingType,
    LiveListing,
    LiveListingDiagnostics,
    LiveListingFetchResult,
    LiveListingsStatus,
)
from optihome.ports import LiveListingError, LiveListingLookupResult

_SEARCH_RADIUS_M: dict[HousingType, float] = {
    HousingType.APARTMENT: 350.0,
    HousingType.VILLA: 200.0,
    HousingType.OFFICETEL: 200.0,
}


class NaverLandListingProvider:
    """Isolated headless Playwright scraper for active Naver Land building listings."""

    def __init__(
        self,
        *,
        transport: FinApiTransport | None = None,
        executable_path: str | None = None,
        max_complex_pages: int = 5,
        max_article_pages: int = 10,
        page_delay_s: float = 0.3,
        clock: Callable[[], float] = time.perf_counter,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        self._transport = transport or FinLandBrowserSession(executable_path=executable_path)
        self._max_complex_pages = max(1, max_complex_pages)
        self._max_article_pages = max(1, max_article_pages)
        self._page_delay_s = max(0.0, page_delay_s)
        self._clock = clock
        self._sleeper = sleeper

    def get_cached_listings(self, candidate: Candidate) -> LiveListingFetchResult | None:
        """Uncached scraper provider: always returns ``None``."""
        del candidate
        return None

    def fetch_listings(
        self,
        candidate: Candidate,
        *,
        force_refresh: bool = False,
    ) -> LiveListingFetchResult:
        """Fetch all active listings for ``candidate``'s building across all trade types."""
        return self.fetch_listings_with_diagnostics(
            candidate,
            force_refresh=force_refresh,
        ).result

    def fetch_listings_with_diagnostics(
        self,
        candidate: Candidate,
        *,
        force_refresh: bool = False,
    ) -> LiveListingLookupResult:
        """Fetch active listings for ``candidate`` alongside structured scrape diagnostics."""
        started = self._clock()
        resolved_complex_id: str | None = None

        if candidate.housing_type is HousingType.DETACHED:
            elapsed_ms = (self._clock() - started) * 1000.0
            result = LiveListingFetchResult(
                status=LiveListingsStatus.UNAVAILABLE,
                listings=(),
                fetched_at=None,
                cache_hit=False,
            )
            return LiveListingLookupResult(
                result=result,
                diagnostics=LiveListingDiagnostics(
                    cache_hit=False,
                    outcome=LiveListingsStatus.UNAVAILABLE,
                    force_refresh=force_refresh,
                    total_fetched_count=0,
                    complex_id=None,
                    fetched_at=None,
                    duration_ms=elapsed_ms,
                ),
            )

        try:
            markers = self._discover_nearby_markers(candidate)
            matched = select_matching_complex(
                candidate,
                markers,
                max_distance_m=_SEARCH_RADIUS_M[candidate.housing_type],
            )
            if matched is None:
                elapsed_ms = (self._clock() - started) * 1000.0
                result = LiveListingFetchResult(
                    status=LiveListingsStatus.UNAVAILABLE,
                    listings=(),
                    fetched_at=None,
                    cache_hit=False,
                )
                return LiveListingLookupResult(
                    result=result,
                    diagnostics=LiveListingDiagnostics(
                        cache_hit=False,
                        outcome=LiveListingsStatus.UNAVAILABLE,
                        force_refresh=force_refresh,
                        total_fetched_count=0,
                        complex_id=None,
                        fetched_at=None,
                        duration_ms=elapsed_ms,
                    ),
                )

            resolved_complex_id = matched.complex_id
            listings = self._fetch_complex_articles(candidate, matched)
            fetched_at = datetime.now(UTC).isoformat()
            elapsed_ms = (self._clock() - started) * 1000.0
            result = LiveListingFetchResult(
                status=LiveListingsStatus.READY,
                listings=listings,
                fetched_at=fetched_at,
                cache_hit=False,
            )
            return LiveListingLookupResult(
                result=result,
                diagnostics=LiveListingDiagnostics(
                    cache_hit=False,
                    outcome=LiveListingsStatus.READY,
                    force_refresh=force_refresh,
                    total_fetched_count=len(listings),
                    complex_id=resolved_complex_id,
                    fetched_at=fetched_at,
                    duration_ms=elapsed_ms,
                ),
            )
        except Exception as exc:
            elapsed_ms = (self._clock() - started) * 1000.0
            diagnostics = LiveListingDiagnostics(
                cache_hit=False,
                outcome=LiveListingsStatus.FAILED,
                force_refresh=force_refresh,
                total_fetched_count=0,
                complex_id=resolved_complex_id,
                fetched_at=None,
                duration_ms=elapsed_ms,
                error=ErrorDiagnostics.from_exception(exc),
            )
            if isinstance(exc, LiveListingError):
                raise LiveListingError(str(exc), diagnostics=diagnostics) from exc
            raise LiveListingError(
                f"Naver Land live listing fetch failed: {exc}",
                diagnostics=diagnostics,
            ) from exc

    def _discover_nearby_markers(self, candidate: Candidate) -> list[NaverComplexMarker]:
        radius_m = _SEARCH_RADIUS_M[candidate.housing_type]
        markers: list[NaverComplexMarker] = []
        seen_ids: set[str] = set()
        last_info: list[object] = []
        seed = ""

        for page_no in range(1, self._max_complex_pages + 1):
            if page_no > 1 and self._page_delay_s > 0:
                self._sleeper(self._page_delay_s)
            body = build_bounded_complexes_body(
                housing_type=candidate.housing_type,
                lat=candidate.lat,
                lon=candidate.lon,
                radius_m=radius_m,
                last_info=last_info,
                seed=seed,
            )
            status, payload = self._transport.fetch_json(
                FRONT_API_BOUNDED_COMPLEXES,
                method="POST",
                body=body,
            )
            if status != 200:
                raise LiveListingError(
                    f"Naver Land boundedComplexes request failed with HTTP {status}."
                )
            parsed = parse_bounded_complexes(payload)
            if parsed is None:
                raise LiveListingError(
                    "Naver Land boundedComplexes returned an invalid or error payload."
                )
            for marker in parsed.markers:
                if marker.complex_id not in seen_ids:
                    seen_ids.add(marker.complex_id)
                    markers.append(marker)
            if not parsed.has_next or not parsed.last_info:
                break
            last_info = parsed.last_info
            seed = parsed.seed or seed

        return markers

    def _fetch_complex_articles(
        self,
        candidate: Candidate,
        marker: NaverComplexMarker,
    ) -> tuple[LiveListing, ...]:
        endpoint = (
            FRONT_API_VILLA_ARTICLE_LIST
            if marker.is_villa or candidate.housing_type is HousingType.VILLA
            else FRONT_API_COMPLEX_ARTICLE_LIST
        )
        listings: list[LiveListing] = []
        seen_ids: set[str] = set()
        last_info: list[object] = []
        seed = ""

        for page_no in range(1, self._max_article_pages + 1):
            if page_no > 1 and self._page_delay_s > 0:
                self._sleeper(self._page_delay_s)
            body = build_article_list_body(
                marker.complex_id,
                last_info=last_info,
                seed=seed,
            )
            status, payload = self._transport.fetch_json(
                endpoint,
                method="POST",
                body=body,
            )
            if status != 200:
                raise LiveListingError(
                    f"Naver Land article list request failed with HTTP {status} "
                    f"for complex {marker.complex_id}."
                )
            parsed = parse_article_list(
                payload,
                housing_type=candidate.housing_type,
                complex_id=marker.complex_id,
            )
            if parsed is None:
                raise LiveListingError(
                    f"Naver Land article list returned an invalid payload "
                    f"for complex {marker.complex_id}."
                )
            for item in parsed.listings:
                if item.article_id not in seen_ids:
                    seen_ids.add(item.article_id)
                    listings.append(item)
            if not parsed.has_next or not parsed.last_info:
                break
            last_info = parsed.last_info
            seed = parsed.seed or seed

        return tuple(listings)

    def close(self) -> None:
        """Close the underlying browser transport cleanly."""
        self._transport.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.close()
