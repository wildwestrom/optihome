"""Application service orchestrating multi-POI commute and budget search."""

from __future__ import annotations

from optihome.adapters.geometry import (
    intersect_isochrones,
    rank_candidates_by_preferred,
)
from optihome.domain import (
    Candidate,
    Priority,
    ResolvedCommuteConstraint,
    SearchCriteria,
    SearchResult,
    classify_outcome,
)
from optihome.ports import Geocoder, HousingRepository, IsochroneProvider


class DestinationNotFoundError(LookupError):
    """Raised when the geocoder cannot resolve a commute destination query."""


class SearchService:
    """Orchestrate multi-POI geocoding, isochrone intersection, querying, and ranking."""

    def __init__(
        self,
        *,
        geocoder: Geocoder,
        isochrone_provider: IsochroneProvider,
        housing_repo: HousingRepository,
    ) -> None:
        self._geocoder = geocoder
        self._isochrone_provider = isochrone_provider
        self._housing_repo = housing_repo

    def search(self, criteria: SearchCriteria) -> SearchResult:
        """Run a multi-POI commute & budget search.

        All ``required`` commute constraints are intersected via ``shapely`` before
        querying the housing database. An empty intersection short-circuits cleanly to
        ``0`` candidates (``SearchOutcome.TOO_FEW``). ``preferred`` constraints never
        filter candidates and are used solely to rank results.
        """
        if not any(c.priority is Priority.REQUIRED for c in criteria.commute_constraints):
            raise ValueError("At least one required CommuteConstraint is required.")

        resolved: list[ResolvedCommuteConstraint] = []
        for constraint in criteria.commute_constraints:
            destination = self._geocoder.geocode(constraint.destination_query)
            if destination is None:
                raise DestinationNotFoundError(
                    f"Could not geocode destination {constraint.label!r}: "
                    f"{constraint.destination_query!r}"
                )
            isochrone_geojson = self._isochrone_provider.get_isochrone(
                point=destination.point,
                max_travel_minutes=constraint.max_travel_minutes,
                transport_mode=constraint.transport_mode,
            )
            resolved.append(
                ResolvedCommuteConstraint(
                    constraint=constraint,
                    destination=destination,
                    isochrone_geojson=isochrone_geojson,
                )
            )

        required_isochrones = [
            rc.isochrone_geojson for rc in resolved if rc.constraint.priority is Priority.REQUIRED
        ]

        required_intersection = intersect_isochrones(required_isochrones)
        if required_intersection is None:
            return SearchResult(
                resolved_constraints=tuple(resolved),
                required_intersection_geojson=None,
                candidates=[],
                outcome=classify_outcome(0),
                total_matching_transactions=0,
            )

        transactions = self._housing_repo.query_transactions_in_area(
            required_intersection,
            housing_types=criteria.housing_types,
            deals=criteria.deals,
        )

        candidates = Candidate.from_transactions(
            housing_types=criteria.housing_types,
            deals=criteria.deals,
            budget=criteria.budget,
            min_floor_space=criteria.min_floor_space,
            transactions=transactions,
        )
        ranked_candidates = rank_candidates_by_preferred(candidates, resolved)

        total_matching = sum(c.transaction_count for c in ranked_candidates)
        outcome = classify_outcome(len(ranked_candidates))

        return SearchResult(
            resolved_constraints=tuple(resolved),
            required_intersection_geojson=required_intersection,
            candidates=ranked_candidates,
            outcome=outcome,
            total_matching_transactions=total_matching,
        )
