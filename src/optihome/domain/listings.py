"""Pure domain types and criteria filtering for active live real-estate listings."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from optihome.domain.models import (
    Deal,
    HousingType,
    LeaseTerm,
    SearchCriteria,
    UnitScope,
    classify_lease_term,
    classify_unit_scope,
    matches_min_floor_space,
)

_HIGH_DEPOSIT_TEXT_GUARD_MULTIPLIER: int = 10
_IGNORED_SHORT_TERM_PHRASES: tuple[str, ...] = ("단기도가능", "단기가능", "단기불가")
_EXPLICIT_SHORT_TERM_PHRASES: tuple[str, ...] = (
    "단기임대",
    "단기매물",
    "단기호실",
    "단기계약",
    "깔세",
)
_SHORT_TERM_MONTHS_RE = re.compile(r"단기(?:[1-9]|10)개월")

_EXPLICIT_PARTIAL_UNIT_PHRASES: tuple[str, ...] = (
    "세대분리",
    "분리세대",
    "분리형세대",
    "부분임대",
    "쉐어하우스",
    "셰어하우스",
    "룸쉐어",
    "독립세대",
)
_PARTIAL_AREA_USAGE_RE = re.compile(r"\d+[pP평]중\d+[pP평]")
_LARGE_UNIT_STUDIO_MIN_AREA_M2: float = 60.0


def _has_partial_unit_keyword(listing: LiveListing) -> bool:
    """Detect explicit partial-unit or sharehouse phrasing in a rental listing's ``feature`` text.

    Guarded against Naver Land false positives:
    - Outright sales (``Deal.SALE``) always return ``False`` (buying a ``세대분리형``
      apartment transfers the entire legal dwelling).
    - Does not match plain ``분리형`` (normal kitchen-separated studios / two-rooms)
      or ``방1`` (``방1 확장``).
    - Matches ``원룸`` only when headline ``floor_space_m2 >= 60.0`` (a studio carved
      out of a large apartment whose combined area is reported).
    """
    if listing.deal is Deal.SALE or not listing.feature:
        return False
    compact = re.sub(r"\s+", "", listing.feature)
    if any(phrase in compact for phrase in _EXPLICIT_PARTIAL_UNIT_PHRASES):
        return True
    if _PARTIAL_AREA_USAGE_RE.search(compact) is not None:
        return True
    return (
        listing.floor_space_m2 is not None
        and not math.isnan(listing.floor_space_m2)
        and listing.floor_space_m2 >= _LARGE_UNIT_STUDIO_MIN_AREA_M2
        and "원룸" in compact
    )


def _has_short_term_keyword(listing: LiveListing) -> bool:
    """Detect explicit short-term-only phrasing in a live listing's ``feature`` text.

    Guarded against real Naver Land false positives:
    - Ignores ``융무보증금`` (does not match ``무보증``; 0-deposit is handled by ratio).
    - Ignores optional/negated phrases (``단기가능``, ``단기도가능``, ``단기불가``).
    - Ignores high-deposit standard leases (``deposit >= 10 * monthly_rent``).
    """
    if listing.deal is not Deal.WOLSE or not listing.feature:
        return False
    if (
        listing.monthly_rent_manwon > 0
        and listing.amount_manwon
        >= _HIGH_DEPOSIT_TEXT_GUARD_MULTIPLIER * listing.monthly_rent_manwon
    ):
        return False
    compact = re.sub(r"\s+", "", listing.feature)
    for ignored in _IGNORED_SHORT_TERM_PHRASES:
        compact = compact.replace(ignored, "")
    if any(phrase in compact for phrase in _EXPLICIT_SHORT_TERM_PHRASES):
        return True
    return _SHORT_TERM_MONTHS_RE.search(compact) is not None


class LiveListingsStatus(StrEnum):
    """Lifecycle status of on-demand live listings for the selected Candidate."""

    IDLE = "idle"
    READY = "ready"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class LiveListing:
    """A single active real-estate listing from an external listings provider."""

    article_id: str
    housing_type: HousingType
    deal: Deal
    amount_manwon: int
    monthly_rent_manwon: int = 0
    floor_space_m2: float | None = None
    floor_info: str = ""
    building_name: str | None = None
    complex_id: str | None = None
    listing_url: str = ""
    broker_office: str | None = None
    feature: str | None = None

    def __post_init__(self) -> None:
        if not self.article_id.strip():
            raise ValueError("article_id must be a non-empty string.")
        if self.amount_manwon < 0:
            raise ValueError("amount_manwon must be non-negative.")
        if self.monthly_rent_manwon < 0:
            raise ValueError("monthly_rent_manwon must be non-negative.")
        if (
            self.floor_space_m2 is not None
            and not math.isnan(self.floor_space_m2)
            and self.floor_space_m2 < 0
        ):
            raise ValueError("floor_space_m2 must be non-negative.")


@dataclass(frozen=True, slots=True)
class LiveListingFetchResult:
    """Unfiltered building-level live listing fetch outcome from a provider or cache."""

    status: LiveListingsStatus
    listings: tuple[LiveListing, ...] = ()
    fetched_at: str | None = None
    cache_hit: bool = False

    def __post_init__(self) -> None:
        if self.status not in (LiveListingsStatus.READY, LiveListingsStatus.UNAVAILABLE):
            raise ValueError(
                "LiveListingFetchResult status must be READY or UNAVAILABLE."
            )
        if self.status is LiveListingsStatus.UNAVAILABLE and self.listings:
            raise ValueError(
                "LiveListingFetchResult with UNAVAILABLE status cannot contain listings."
            )


@dataclass(frozen=True, slots=True)
class LiveListingsState:
    """Criteria-filtered UI display state for a selected Candidate's live listings."""

    status: LiveListingsStatus = LiveListingsStatus.IDLE
    listings: tuple[LiveListing, ...] = ()
    total_cached_count: int = 0
    fetched_at: str | None = None
    cache_hit: bool = False
    error: str | None = None

    def __post_init__(self) -> None:
        if self.total_cached_count < 0:
            raise ValueError("total_cached_count must be non-negative.")
        if self.total_cached_count < len(self.listings):
            raise ValueError("total_cached_count cannot be less than len(listings).")
        if self.status is not LiveListingsStatus.READY and self.listings:
            raise ValueError("Only READY LiveListingsState may contain listings.")
        if self.status is LiveListingsStatus.FAILED and (
            self.error is None or not self.error.strip()
        ):
            raise ValueError(
                "LiveListingsState with FAILED status requires a non-empty error message."
            )


def filter_live_listings(
    listings: Iterable[LiveListing],
    *,
    criteria: SearchCriteria,
) -> tuple[LiveListing, ...]:
    """Filter cached building listings strictly to those matching active ``criteria``.

    Reuses ``Budget.matches_amounts`` (same semantics as ``Spec.Budget.matches``) and
    ``matches_min_floor_space`` (excluding missing/NaN areas when ``min_floor_space`` is set).
    ``criteria.deals is None`` allows all deals; an empty tuple ``()`` matches none.
    """
    allowed_deals = None if criteria.deals is None else frozenset(criteria.deals)
    matched: list[LiveListing] = []
    for listing in listings:
        if allowed_deals is not None and listing.deal not in allowed_deals:
            continue
        if (
            not criteria.include_short_term
            and classify_lease_term(
                listing.deal,
                listing.amount_manwon,
                listing.monthly_rent_manwon,
                None,
                has_short_term_keyword=_has_short_term_keyword(listing),
            )
            is LeaseTerm.SHORT_TERM
        ):
            continue
        if (
            not criteria.include_partial_unit
            and classify_unit_scope(
                listing.deal,
                listing.amount_manwon,
                listing.monthly_rent_manwon,
                None,
                has_partial_unit_keyword=_has_partial_unit_keyword(listing),
            )
            is UnitScope.PARTIAL_UNIT
        ):
            continue
        if not criteria.budget.matches_amounts(
            deal=listing.deal,
            amount_manwon=listing.amount_manwon,
            monthly_rent_manwon=listing.monthly_rent_manwon,
        ):
            continue
        if not matches_min_floor_space(criteria.min_floor_space, listing.floor_space_m2):
            continue
        matched.append(listing)
    return tuple(matched)

