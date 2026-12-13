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

LIVE_SCAN_CAP: int = 10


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
    min_candidates: int = MIN_CANDIDATES,
    scan_cap: int = LIVE_SCAN_CAP,
) -> LiveVerificationResult:
    """Scan ranked candidates against active live listings up to ``scan_cap``.

    Mirrors ``Spec.LiveVerification.verifyLiveListings``:
    - Stops early once ``min_candidates`` return ``LiveCheckStatus.LIVE`` or
      ``scan_cap`` lookups have been performed.
    - Drops candidates returning ``LiveCheckStatus.NO_LISTINGS``.
    - Retains ``LiveCheckStatus.LOOKUP_FAILED`` candidates in ``unverified``
      (counted toward ``scan_cap``, not toward ``min_candidates``).
    - Leaves remaining unvisited candidates in ``unchecked`` in ranked order.
    """
    if min_candidates < 0:
        raise ValueError("min_candidates must be non-negative.")
    if scan_cap < 0:
        raise ValueError("scan_cap must be non-negative.")

    verified: list[Candidate] = []
    unverified: list[Candidate] = []
    scanned = 0
    cand_list = list(candidates)

    for idx, cand in enumerate(cand_list):
        if len(verified) >= min_candidates or scanned >= scan_cap:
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


def classify_verified_outcome(
    result: LiveVerificationResult,
    *,
    min_candidates: int = MIN_CANDIDATES,
    max_candidates: int = MAX_CANDIDATES,
) -> SearchOutcome:
    """Classify a ``LiveVerificationResult`` mirroring ``Spec.LiveVerification.classifyVerifiedOutcome``.

    Returns ``SearchOutcome.TOO_FEW`` whenever fewer than ``min_candidates`` verified
    candidates were found, even if unverified or unchecked candidates remain. Otherwise
    evaluates ``classify_outcome`` against the remaining pool
    (``verified + unverified + unchecked``).
    """
    if len(result.verified) < min_candidates:
        return SearchOutcome.TOO_FEW
    remaining_count = len(result.verified) + len(result.unverified) + len(result.unchecked)
    return classify_outcome(
        remaining_count,
        min_candidates=min_candidates,
        max_candidates=max_candidates,
    )
