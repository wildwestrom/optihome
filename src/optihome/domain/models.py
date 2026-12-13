"""Core domain types and pure rules mirroring the Lean spec in ``spec/``."""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from optihome.domain.diagnostics import (
    FilterCascadeCounts,
    FilterDimensionCounts,
    SearchDiagnostics,
    TransactionFunnel,
)

if TYPE_CHECKING:
    from optihome.domain.inspection import CandidateKey
    from optihome.domain.listings import LiveListingsState
    from optihome.domain.live_verification import LiveVerificationResult

MIN_CANDIDATES: int = 3
MAX_CANDIDATES: int = 10


class HousingType(StrEnum):
    """The category of residential building in the housing dataset.

    Detached and multi-family single-building houses are excluded because Naver Land's
    complex-based live listing lookup does not support them.
    """

    APARTMENT = "apartment"
    VILLA = "villa"
    OFFICETEL = "officetel"


_SUPPORTED_HOUSING_TYPES: frozenset[HousingType] = frozenset(HousingType)


class Deal(StrEnum):
    """The transaction or lease structure for a housing listing."""

    SALE = "sale"
    JEONSE = "jeonse"
    WOLSE = "wolse"


class LeaseTerm(StrEnum):
    """Whether a lease is a standard long-term lease or a short-term rental (단기임대).

    Mirrors ``Spec.Housing.LeaseTerm``. Kept separate from ``Deal`` because a short-term
    rental is still financially a ``wolse`` (deposit + monthly rent) deal.
    """

    STANDARD = "standard"
    SHORT_TERM = "short_term"


_MIN_STANDARD_LEASE_MONTHS: int = 11
_SHORT_TERM_DEPOSIT_RENT_MULTIPLIER: int = 3


def classify_lease_term(
    deal: Deal,
    amount_manwon: int,
    monthly_rent_manwon: int,
    lease_months: int | None = None,
    *,
    has_short_term_keyword: bool = False,
) -> LeaseTerm:
    """Classify a deal's lease term mirroring ``Spec.Budget.classifyLeaseTerm``.

    - ``SALE`` and ``JEONSE`` are always ``LeaseTerm.STANDARD``.
    - For ``WOLSE``, when ``lease_months`` is recorded (MOLIT ``계약기간`` ``end - start``),
      values ``< 11`` classify as ``SHORT_TERM`` and ``>= 11`` classify as ``STANDARD``
      (11-month ``YYYYMM`` spans cover 1-year leases starting on the 1st of a month).
    - When ``lease_months`` is ``None`` (live listings or MOLIT rows missing ``계약기간``),
      falls back to ``has_short_term_keyword`` or
      ``monthly_rent_manwon > 0 and amount_manwon <= 3 * monthly_rent_manwon``.
    """
    if deal is not Deal.WOLSE:
        return LeaseTerm.STANDARD
    if lease_months is not None:
        return (
            LeaseTerm.SHORT_TERM
            if lease_months < _MIN_STANDARD_LEASE_MONTHS
            else LeaseTerm.STANDARD
        )
    if has_short_term_keyword or (
        monthly_rent_manwon > 0
        and amount_manwon <= _SHORT_TERM_DEPOSIT_RENT_MULTIPLIER * monthly_rent_manwon
    ):
        return LeaseTerm.SHORT_TERM
    return LeaseTerm.STANDARD


class UnitScope(StrEnum):
    """Whether a housing listing covers an entire legal dwelling unit or a subdivided portion.

    Mirrors ``Spec.Housing.UnitScope``. Under the Korean Building Act, a split-unit
    apartment (``세대분리형``) is registered as one unit, so both MOLIT and Naver Land
    display the combined floor area even when only an attached studio or shared room is rented.
    """

    WHOLE_UNIT = "whole_unit"
    PARTIAL_UNIT = "partial_unit"


_EFFECTIVE_COST_RENT_MULTIPLIER: int = 240  # 5% annual conversion: deposit * 5 / 1200 + rent


def effective_monthly_cost_240(amount_manwon: int, monthly_rent_manwon: int) -> int:
    """Compute scaled monthly rental cost in exact integer arithmetic (``Spec.Budget.effectiveMonthlyCost240``)."""
    return amount_manwon + _EFFECTIVE_COST_RENT_MULTIPLIER * monthly_rent_manwon


def classify_unit_scope(
    deal: Deal,
    amount_manwon: int,
    monthly_rent_manwon: int,
    peer_median_effective_240: int | None = None,
    *,
    has_partial_unit_keyword: bool = False,
) -> UnitScope:
    """Classify a deal's unit scope mirroring ``Spec.Budget.classifyUnitScope``.

    - ``SALE`` is always ``UnitScope.WHOLE_UNIT``.
    - For ``JEONSE`` and ``WOLSE``, returns ``PARTIAL_UNIT`` if ``has_partial_unit_keyword``
      is ``True`` or if ``peer_median_effective_240`` is recorded and
      ``2 * effective_monthly_cost_240(amount_manwon, monthly_rent_manwon) < peer_median_effective_240``.
    - Otherwise returns ``WHOLE_UNIT``.
    """
    if deal is Deal.SALE:
        return UnitScope.WHOLE_UNIT
    if has_partial_unit_keyword:
        return UnitScope.PARTIAL_UNIT
    if (
        peer_median_effective_240 is not None
        and 2 * effective_monthly_cost_240(amount_manwon, monthly_rent_manwon)
        < peer_median_effective_240
    ):
        return UnitScope.PARTIAL_UNIT
    return UnitScope.WHOLE_UNIT


class Precision(StrEnum):
    """How accurately a housing location was geocoded; un-geocoded records are excluded."""

    JIBUN = "jibun"
    ROAD_ADDR = "road_addr"
    ROAD_DONG = "road_dong"
    ROAD = "road"
    DONG = "dong"


class TransportMode(StrEnum):
    """Travel mode used when computing commute isochrones."""

    PUBLIC_TRANSPORT = "public_transport"
    DRIVING = "driving"
    WALKING = "walking"
    CYCLING = "cycling"


class Priority(StrEnum):
    """Whether a commute constraint filters candidates out or only informs ranking and trade-offs."""

    REQUIRED = "required"
    PREFERRED = "preferred"


class SearchOutcome(StrEnum):
    """The result band of a candidate search."""

    TOO_FEW = "too_few"
    TARGET_REACHED = "target_reached"
    TOO_MANY = "too_many"


class SortKind(StrEnum):
    """How matching housing candidates are ordered for presentation (``Spec.Sorting``)."""

    DEFAULT = "default"
    SHORTEST_COMMUTE = "shortest_commute"
    LOWEST_PRICE = "lowest_price"
    LARGEST_FLOOR_SPACE = "largest_floor_space"


@dataclass(frozen=True, slots=True)
class SortCriterion:
    """Candidate sorting criterion mirroring ``Spec.Sorting.SortCriterion``."""

    kind: SortKind = SortKind.DEFAULT
    destination_label: str | None = None

    def __post_init__(self) -> None:
        if self.kind is not SortKind.SHORTEST_COMMUTE and self.destination_label is not None:
            object.__setattr__(self, "destination_label", None)

    @classmethod
    def default(cls) -> SortCriterion:
        """Return the default relevance ordering."""
        return cls(kind=SortKind.DEFAULT)

    @classmethod
    def shortest_commute(cls, destination_label: str | None = None) -> SortCriterion:
        """Return shortest-commute ordering, optionally targeting a single destination label."""
        return cls(kind=SortKind.SHORTEST_COMMUTE, destination_label=destination_label)

    @classmethod
    def lowest_price(cls) -> SortCriterion:
        """Return lowest-price ordering grouped by deal type."""
        return cls(kind=SortKind.LOWEST_PRICE)

    @classmethod
    def largest_floor_space(cls) -> SortCriterion:
        """Return largest-floor-space ordering with missing floor space strictly last."""
        return cls(kind=SortKind.LARGEST_FLOOR_SPACE)


@dataclass(frozen=True, slots=True)
class GeoPoint:
    """WGS84 geographic coordinate pair."""

    lat: float
    lon: float


@dataclass(frozen=True, slots=True)
class GeocodedLocation:
    """A resolved destination address with WGS84 coordinates."""

    query: str
    lat: float
    lon: float
    road_address: str = ""
    jibun_address: str = ""

    @property
    def point(self) -> GeoPoint:
        """Return the WGS84 point for this geocoded location."""
        return GeoPoint(lat=self.lat, lon=self.lon)

    @property
    def display_address(self) -> str:
        """Return the preferred human-readable address string."""
        return self.road_address or self.jibun_address or self.query


@dataclass(frozen=True, slots=True)
class Transaction:
    """A single geocoded historical real-estate transaction record."""

    housing_type: HousingType
    deal: Deal
    amount_manwon: int
    monthly_rent_manwon: int
    floor_space: float | None
    location_id: int
    precision: Precision
    lat: float = 0.0
    lon: float = 0.0
    sigungu: str = ""
    jibun: str = ""
    road: str = ""
    building_name: str | None = None
    contract_date: str = ""
    lease_months: int | None = None
    peer_median_effective_240: int | None = None

    @property
    def display_address(self) -> str:
        """Return a concise human-readable address for this transaction's location."""
        parts = [p for p in (self.sigungu, self.road or self.jibun) if p]
        return " ".join(parts)


@dataclass(frozen=True, slots=True)
class Budget:
    """Maximum spending limits for housing search, expressed in manwon (10,000 KRW)."""

    max_sale: int | None = None
    max_deposit: int | None = None
    max_monthly_rent: int | None = None

    def matches_amounts(
        self,
        *,
        deal: Deal,
        amount_manwon: int,
        monthly_rent_manwon: int = 0,
    ) -> bool:
        """Check whether a deal and price/rent pair are affordable under this budget."""
        if deal is Deal.SALE:
            return self.max_sale is None or amount_manwon <= self.max_sale
        if deal is Deal.JEONSE:
            return self.max_deposit is None or amount_manwon <= self.max_deposit
        # Deal.WOLSE
        deposit_ok = self.max_deposit is None or amount_manwon <= self.max_deposit
        rent_ok = self.max_monthly_rent is None or monthly_rent_manwon <= self.max_monthly_rent
        return deposit_ok and rent_ok

    def matches(self, tx: Transaction) -> bool:
        """Check whether a transaction is affordable under this budget."""
        return self.matches_amounts(
            deal=tx.deal,
            amount_manwon=tx.amount_manwon,
            monthly_rent_manwon=tx.monthly_rent_manwon,
        )


def matches_min_floor_space(
    min_floor_space: float | None,
    floor_space: float | None,
) -> bool:
    """Check whether ``floor_space`` meets ``min_floor_space`` (excluding None/NaN when set)."""
    if min_floor_space is None:
        return True
    if floor_space is None or math.isnan(floor_space):
        return False
    return floor_space >= min_floor_space


@dataclass(frozen=True, slots=True)
class TransactionFilterResult:
    """Grouped ``Candidate`` list paired with the full ``TransactionFunnel``."""

    candidates: list[Candidate]
    funnel: TransactionFunnel


@dataclass(frozen=True, slots=True)
class Candidate:
    """A deduplicated geocoded location for a single (location_id, housing_type, deal)."""

    location_id: int
    housing_type: HousingType
    deal: Deal
    precision: Precision
    transaction_count: int
    lat: float = 0.0
    lon: float = 0.0
    address: str = ""
    building_name: str | None = None
    latest_amount_manwon: int = 0
    latest_monthly_rent_manwon: int = 0
    latest_floor_space: float | None = None
    latest_contract_date: str = ""
    matched_preferred: tuple[str, ...] = ()
    commute_minutes: tuple[tuple[str, int], ...] = ()

    def commute_minutes_for(self, label: str) -> int | None:
        """Return computed travel duration in minutes for ``label``, or ``None`` if missing."""
        for item_label, minutes in self.commute_minutes:
            if item_label == label:
                return minutes
        return None

    @property
    def commute_minutes_map(self) -> dict[str, int]:
        """Return a dict mapping constraint label to computed travel minutes."""
        return dict(self.commute_minutes)

    @classmethod
    def from_transactions_with_diagnostics(
        cls,
        housing_types: Sequence[HousingType] | None,
        deals: Sequence[Deal] | None,
        budget: Budget,
        min_floor_space: float | None,
        transactions: Iterable[Transaction],
        *,
        include_short_term: bool = False,
        include_partial_unit: bool = False,
        raw_record_count: int | None = None,
        excluded_precision_none: int = 0,
    ) -> TransactionFilterResult:
        """Filter transactions, group into candidates, and capture full funnel counts.

        Follows ``Spec.Candidate.fromTransactions``:
        - ``housing_types is None`` allows all; an empty sequence ``[]`` matches none.
        - ``deals is None`` allows all; an empty sequence ``[]`` matches none.
        - Short-term ``wolse`` transactions (``LeaseTerm.SHORT_TERM``) are excluded unless
          ``include_short_term`` is ``True``.
        - Partial-unit rental transactions (``UnitScope.PARTIAL_UNIT``) are excluded unless
          ``include_partial_unit`` is ``True``.
        - ``budget.matches(tx)`` must hold.
        - When ``min_floor_space`` is set, missing/NaN ``floor_space`` is strictly excluded.
        - All geocoded ``Precision`` levels are included and preserved.
        """
        allowed_housing = None if housing_types is None else frozenset(housing_types)
        allowed_deals = None if deals is None else frozenset(deals)

        geocoded_count = 0
        after_housing = 0
        after_deal = 0
        after_budget = 0
        after_floor = 0

        ind_fail_housing = 0
        ind_fail_deal = 0
        ind_fail_budget = 0
        ind_fail_floor = 0

        groups: dict[tuple[int, HousingType, Deal], list[Transaction]] = {}
        for tx in transactions:
            if tx.housing_type not in _SUPPORTED_HOUSING_TYPES:
                continue
            geocoded_count += 1
            housing_ok = allowed_housing is None or tx.housing_type in allowed_housing
            lease_term_ok = (
                include_short_term
                or classify_lease_term(
                    tx.deal,
                    tx.amount_manwon,
                    tx.monthly_rent_manwon,
                    tx.lease_months,
                )
                is LeaseTerm.STANDARD
            )
            unit_scope_ok = (
                include_partial_unit
                or classify_unit_scope(
                    tx.deal,
                    tx.amount_manwon,
                    tx.monthly_rent_manwon,
                    tx.peer_median_effective_240,
                )
                is UnitScope.WHOLE_UNIT
            )
            deal_ok = (
                (allowed_deals is None or tx.deal in allowed_deals)
                and lease_term_ok
                and unit_scope_ok
            )
            budget_ok = budget.matches(tx)
            floor_ok = matches_min_floor_space(min_floor_space, tx.floor_space)

            if not housing_ok:
                ind_fail_housing += 1
            if not deal_ok:
                ind_fail_deal += 1
            if not budget_ok:
                ind_fail_budget += 1
            if not floor_ok:
                ind_fail_floor += 1

            if not housing_ok:
                continue
            after_housing += 1
            if not deal_ok:
                continue
            after_deal += 1
            if not budget_ok:
                continue
            after_budget += 1
            if not floor_ok:
                continue
            after_floor += 1

            key = (tx.location_id, tx.housing_type, tx.deal)
            groups.setdefault(key, []).append(tx)

        candidates: list[Candidate] = []
        for (location_id, housing_type, deal), txs in groups.items():
            # Pick the most recent contract as the representative display record.
            rep = max(txs, key=lambda t: t.contract_date)
            candidates.append(
                cls(
                    location_id=location_id,
                    housing_type=housing_type,
                    deal=deal,
                    precision=rep.precision,
                    transaction_count=len(txs),
                    lat=rep.lat,
                    lon=rep.lon,
                    address=rep.display_address,
                    building_name=rep.building_name,
                    latest_amount_manwon=rep.amount_manwon,
                    latest_monthly_rent_manwon=rep.monthly_rent_manwon,
                    latest_floor_space=rep.floor_space,
                    latest_contract_date=rep.contract_date,
                )
            )

        raw_count = (
            raw_record_count
            if raw_record_count is not None
            else geocoded_count + excluded_precision_none
        )
        funnel = TransactionFunnel(
            raw_record_count=raw_count,
            excluded_precision_none=excluded_precision_none,
            geocoded_count=geocoded_count,
            sequential_cascade=FilterCascadeCounts(
                input_count=geocoded_count,
                after_housing_type=after_housing,
                after_deal=after_deal,
                after_budget=after_budget,
                after_floor_space=after_floor,
            ),
            independent_failures=FilterDimensionCounts(
                housing_type=ind_fail_housing,
                deal=ind_fail_deal,
                budget=ind_fail_budget,
                floor_space=ind_fail_floor,
            ),
            surviving_transaction_count=after_floor,
            candidate_count=len(candidates),
        )
        return TransactionFilterResult(candidates=candidates, funnel=funnel)

    @classmethod
    def from_transactions(
        cls,
        housing_types: Sequence[HousingType] | None,
        deals: Sequence[Deal] | None,
        budget: Budget,
        min_floor_space: float | None,
        transactions: Iterable[Transaction],
        *,
        include_short_term: bool = False,
        include_partial_unit: bool = False,
    ) -> list[Candidate]:
        """Filter transactions then group surviving ones by (location_id, housing_type, deal)."""
        return cls.from_transactions_with_diagnostics(
            housing_types=housing_types,
            deals=deals,
            budget=budget,
            min_floor_space=min_floor_space,
            transactions=transactions,
            include_short_term=include_short_term,
            include_partial_unit=include_partial_unit,
        ).candidates


def classify_outcome(
    count: int,
    min_candidates: int = MIN_CANDIDATES,
    max_candidates: int = MAX_CANDIDATES,
) -> SearchOutcome:
    """Classify a candidate count against the target lower and upper bounds."""
    if count < min_candidates:
        return SearchOutcome.TOO_FEW
    if count <= max_candidates:
        return SearchOutcome.TARGET_REACHED
    return SearchOutcome.TOO_MANY


def resolve_outcome(outcome: SearchOutcome, has_unanswered_topics: bool) -> SearchOutcome:
    """Resolve a numeric search outcome against whether unanswered narrowing topics remain.

    Mirrors ``Spec.Outcome.resolveOutcome``: ``TOO_MANY`` falls back to ``TARGET_REACHED``
    once no unanswered topics remain.
    """
    if outcome is SearchOutcome.TOO_MANY and not has_unanswered_topics:
        return SearchOutcome.TARGET_REACHED
    return outcome


@dataclass(frozen=True, slots=True)
class CommuteConstraint:
    """A commute requirement to a destination within a maximum travel time."""

    label: str
    destination_query: str
    max_travel_minutes: int
    priority: Priority = Priority.REQUIRED
    transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT


@dataclass(frozen=True, slots=True)
class ResolvedCommuteConstraint:
    """A commute constraint resolved to a geocoded destination and isochrone GeoJSON."""

    constraint: CommuteConstraint
    destination: GeocodedLocation
    isochrone_geojson: dict[str, Any]

    @property
    def summary_label(self) -> str:
        """Return a concise human-readable summary of this resolved commute constraint."""
        priority_label = "필수" if self.constraint.priority is Priority.REQUIRED else "선호"
        return (
            f"[{priority_label}] {self.constraint.label} "
            f"({self.constraint.max_travel_minutes}분): {self.destination.display_address}"
        )


@dataclass(frozen=True, slots=True)
class SearchCriteria:
    """Inputs for a multi-POI commute and budget search."""

    commute_constraints: tuple[CommuteConstraint, ...]
    budget: Budget
    housing_types: tuple[HousingType, ...] | None = None
    deals: tuple[Deal, ...] | None = None
    min_floor_space: float | None = None
    sort_criterion: SortCriterion = field(default_factory=SortCriterion.default)
    include_short_term: bool = False
    include_partial_unit: bool = False

    @property
    def has_required_commute(self) -> bool:
        """Return whether at least one required ``CommuteConstraint`` is present."""
        return any(c.priority is Priority.REQUIRED for c in self.commute_constraints)


@dataclass(frozen=True, slots=True)
class SearchResult:
    """Complete output of a multi-POI commute and budget search."""

    resolved_constraints: tuple[ResolvedCommuteConstraint, ...]
    required_intersection_geojson: dict[str, Any] | None
    candidates: list[Candidate]
    outcome: SearchOutcome
    total_matching_transactions: int
    diagnostics: SearchDiagnostics | None = None
    preferred_overlap_geojson: dict[str, Any] | None = None
    commute_minutes_estimated: bool = False
    live_verification: LiveVerificationResult | None = None
    live_listings_by_candidate: dict[CandidateKey, LiveListingsState] = field(
        default_factory=dict
    )
