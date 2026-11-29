"""Application service orchestrating single-POI commute and budget search."""

from __future__ import annotations

from optihome.domain import (
    Candidate,
    SearchCriteria,
    SearchResult,
    classify_outcome,
)
from optihome.ports import Geocoder, HousingRepository, IsochroneProvider


class DestinationNotFoundError(LookupError):
    """Raised when the geocoder cannot resolve the user's destination query."""


class SinglePoiSearchService:
    """Orchestrate geocoding, isochrone lookup, spatial query, filtering, and classification."""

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
        """Run a complete single-POI commute & budget search."""
        destination = self._geocoder.geocode(criteria.destination_query)
        if destination is None:
            raise DestinationNotFoundError(
                f"Could not geocode destination: {criteria.destination_query!r}"
            )

        isochrone_geojson = self._isochrone_provider.get_isochrone(
            point=destination.point,
            max_travel_minutes=criteria.max_travel_minutes,
            transport_mode=criteria.transport_mode,
        )

        transactions = self._housing_repo.query_transactions_in_area(
            isochrone_geojson,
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

        total_matching = sum(c.transaction_count for c in candidates)
        outcome = classify_outcome(len(candidates))

        return SearchResult(
            destination=destination,
            isochrone_geojson=isochrone_geojson,
            candidates=candidates,
            outcome=outcome,
            total_matching_transactions=total_matching,
        )
