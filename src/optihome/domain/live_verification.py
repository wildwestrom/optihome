"""Pure live-listing verification rules mirroring ``Spec.LiveVerification``."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import assert_never

from optihome.domain.models import (
    MAX_CANDIDATES,
    MIN_CANDIDATES,
    Candidate,
    SearchOutcome,
    classify_outcome,
)

LIVE_SCAN_CAP: int = 50


class LiveCheckStatus(StrEnum):
    """Result of checking a single candidate against active live listings."""

    LIVE = "live"
    NO_LISTINGS = "no_listings"
    LOOKUP_FAILED = "lookup_failed"


LiveCheckFn = Callable[[Candidate], LiveCheckStatus]


@dataclass(frozen=True, slots=True)
class LiveVerificationResult:
    """Outcome of scanning ranked candidates against active live listings."""

    verified: tuple[Candidate, ...] = ()
    unverified: tuple[Candidate, ...] = ()
    unchecked: tuple[Candidate, ...] = ()
    scanned_count: int = 0

    def __post_init__(self) -> None:
        if self.scanned_count < 0:
            raise ValueError("scanned_count must be non-negative.")

    @property
    def remaining_pool(self) -> list[Candidate]:
        """Return ``verified + unverified + unchecked`` preserving ranked order within each tier."""
        return [*self.verified, *self.unverified, *self.unchecked]


def verify_live_listings(
    check_live_listing: LiveCheckFn,
    candidates: Sequence[Candidate],
    *,
    target_verified: int = MAX_CANDIDATES,
    scan_cap: int = LIVE_SCAN_CAP,
) -> LiveVerificationResult:
    """Scan ranked candidates against active live listings up to ``scan_cap``.

    Mirrors ``Spec.LiveVerification.verifyLiveListings``:
    - Stops early once ``target_verified`` return ``LiveCheckStatus.LIVE`` or
      ``scan_cap`` lookups have been performed.
    - Drops candidates returning ``LiveCheckStatus.NO_LISTINGS``.
    - Retains ``LiveCheckStatus.LOOKUP_FAILED`` candidates in ``unverified``
      (counted toward ``scan_cap``, not toward ``target_verified``).
    - Leaves remaining unvisited candidates in ``unchecked`` in ranked order.
    """
    if target_verified < 0:
        raise ValueError("target_verified must be non-negative.")
    if scan_cap < 0:
        raise ValueError("scan_cap must be non-negative.")

    verified: list[Candidate] = []
    unverified: list[Candidate] = []
    scanned = 0
    cand_list = list(candidates)

    for idx, cand in enumerate(cand_list):
        if len(verified) >= target_verified or scanned >= scan_cap:
            return LiveVerificationResult(
                verified=tuple(verified),
                unverified=tuple(unverified),
                unchecked=tuple(cand_list[idx:]),
                scanned_count=scanned,
            )
        status = check_live_listing(cand)
        scanned += 1
        if status is LiveCheckStatus.LIVE:
            verified.append(cand)
        elif status is LiveCheckStatus.LOOKUP_FAILED:
            unverified.append(cand)
        elif status is LiveCheckStatus.NO_LISTINGS:
            pass
        else:
            assert_never(status)

    return LiveVerificationResult(
        verified=tuple(verified),
        unverified=tuple(unverified),
        unchecked=(),
        scanned_count=scanned,
    )


def select_display_candidates(
    result: LiveVerificationResult,
    *,
    display_limit: int = MAX_CANDIDATES,
    scan_complete: bool = True,
) -> list[Candidate]:
    """Select ranked candidates to display mirroring ``Spec.LiveVerification.selectDisplayCandidates``.

    While ``scan_complete`` is ``False``, streams only confirmed ``verified`` candidates
    (up to ``display_limit``), holding back ``unverified`` candidates until scanning finishes.
    Once ``scan_complete`` is ``True``, prioritizes ``verified`` candidates and backfills
    with ``unverified`` candidates up to ``display_limit``.
    """
    if display_limit < 0:
        raise ValueError("display_limit must be non-negative.")
    if scan_complete:
        return [*result.verified, *result.unverified][:display_limit]
    return list(result.verified[:display_limit])


def classify_verified_outcome(
    result: LiveVerificationResult,
    *,
    min_candidates: int = MIN_CANDIDATES,
    max_candidates: int = MAX_CANDIDATES,
    scan_complete: bool = True,
) -> SearchOutcome:
    """Classify a ``LiveVerificationResult`` mirroring ``Spec.LiveVerification.classifyVerifiedOutcome``.

    When ``scan_complete`` is ``True`` and fewer than ``min_candidates`` verified candidates
    were found, returns ``SearchOutcome.TOO_FEW`` even if unverified or unchecked candidates
    remain. While ``scan_complete`` is ``False`` (or once ``min_candidates`` are verified),
    evaluates ``classify_outcome`` against the remaining pool so mid-scan snapshots do not
    prematurely trigger ``TOO_FEW`` when enough candidates remain.
    """
    if scan_complete and len(result.verified) < min_candidates:
        return SearchOutcome.TOO_FEW
    remaining_count = len(result.verified) + len(result.unverified) + len(result.unchecked)
    return classify_outcome(
        remaining_count,
        min_candidates=min_candidates,
        max_candidates=max_candidates,
    )


def apply_on_demand_live_check(
    result: LiveVerificationResult,
    candidate: Candidate,
    status: LiveCheckStatus,
) -> LiveVerificationResult:
    """Fold an on-demand live-listing check for ``candidate`` into ``result``.

    Mirrors ``Spec.LiveVerification.applyOnDemandLiveCheck`` without consuming
    ``scanned_count``.
    """
    remaining_unchecked = tuple(c for c in result.unchecked if c != candidate)
    remaining_unverified = tuple(c for c in result.unverified if c != candidate)

    if status is LiveCheckStatus.LIVE:
        verified = (
            result.verified
            if any(c == candidate for c in result.verified)
            else (*result.verified, candidate)
        )
        return LiveVerificationResult(
            verified=verified,
            unverified=remaining_unverified,
            unchecked=remaining_unchecked,
            scanned_count=result.scanned_count,
        )
    if status is LiveCheckStatus.NO_LISTINGS:
        return LiveVerificationResult(
            verified=tuple(c for c in result.verified if c != candidate),
            unverified=remaining_unverified,
            unchecked=remaining_unchecked,
            scanned_count=result.scanned_count,
        )
    if status is LiveCheckStatus.LOOKUP_FAILED:
        if any(c == candidate for c in result.verified):
            unverified = remaining_unverified
        elif any(c == candidate for c in result.unverified):
            unverified = result.unverified
        else:
            unverified = (*result.unverified, candidate)
        return LiveVerificationResult(
            verified=result.verified,
            unverified=unverified,
            unchecked=remaining_unchecked,
            scanned_count=result.scanned_count,
        )
    assert_never(status)
