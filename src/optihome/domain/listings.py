"""Pure domain types and criteria filtering for active live real-estate listings."""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from optihome.domain.models import (
    Deal,
    HousingType,
    SearchCriteria,
    matches_min_floor_space,
)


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

