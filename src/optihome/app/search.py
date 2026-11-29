"""Application service orchestrating multi-POI commute and budget search."""

from __future__ import annotations

import time
from collections.abc import Callable

from optihome.adapters.geometry import (
    intersect_isochrones,
    rank_candidates_by_preferred,
)
from optihome.app._diagnostics import (
    call_geocoder,
    call_housing_query,
    call_isochrone,
)
from optihome.domain import (
    Candidate,
    GeocodeDiagnostics,
    IsochroneDiagnostics,
    Priority,
    ResolvedCommuteConstraint,
    RunContext,
    SearchCriteria,
    SearchDiagnostics,
    SearchResult,
    TransactionFunnel,
    classify_outcome,
    summarize_geojson,
)
from optihome.ports import Geocoder, HousingRepository, IsochroneProvider


class DestinationNotFoundError(LookupError):
    """Raised when the geocoder cannot resolve a commute destination query."""

    def __init__(
        self,
        message: str,
        *,
        geocode_diagnostics: GeocodeDiagnostics | None = None,
        run_context: RunContext | None = None,
    ) -> None:
        super().__init__(message)
        self.geocode_diagnostics = geocode_diagnostics
        self.run_context = run_context


class SearchService:
    """Orchestrate multi-POI geocoding, isochrone intersection, querying, and ranking."""

    def __init__(
        self,
        *,
        geocoder: Geocoder,
        isochrone_provider: IsochroneProvider,
        housing_repo: HousingRepository,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._geocoder = geocoder
        self._isochrone_provider = isochrone_provider
        self._housing_repo = housing_repo
        self._clock = clock

    def search(
        self,
        criteria: SearchCriteria,
        *,
        run_context: RunContext | None = None,
    ) -> SearchResult:
        """Run a multi-POI commute & budget search with correlated pipeline diagnostics.

        All ``required`` commute constraints are intersected via ``shapely`` before
        querying the housing database. An empty intersection short-circuits cleanly to
        ``0`` candidates (``SearchOutcome.TOO_FEW``). ``preferred`` constraints never
        filter candidates and are used solely to rank results.
        """
        if not any(c.priority is Priority.REQUIRED for c in criteria.commute_constraints):
            raise ValueError("At least one required CommuteConstraint is required.")

        start = self._clock()
        resolved: list[ResolvedCommuteConstraint] = []
        geocode_diags: list[GeocodeDiagnostics] = []
        isochrone_diags: list[IsochroneDiagnostics] = []

        for constraint in criteria.commute_constraints:
            geo_res = call_geocoder(self._geocoder, constraint.destination_query, clock=self._clock)
            geocode_diags.append(geo_res.diagnostics)
            destination = geo_res.location
            if destination is None:
                raise DestinationNotFoundError(
                    f"Could not geocode destination {constraint.label!r}: "
                    f"{constraint.destination_query!r}",
                    geocode_diagnostics=geo_res.diagnostics,
                    run_context=run_context,
                )

            iso_res = call_isochrone(
                self._isochrone_provider,
                point=destination.point,
                max_travel_minutes=constraint.max_travel_minutes,
                transport_mode=constraint.transport_mode,
                destination_label=constraint.label,
                destination_query=constraint.destination_query,
                clock=self._clock,
            )
            isochrone_diags.append(iso_res.diagnostics)
            resolved.append(
                ResolvedCommuteConstraint(
                    constraint=constraint,
                    destination=destination,
                    isochrone_geojson=iso_res.geometry,
                )
            )

        required_isochrones = [
            rc.isochrone_geojson for rc in resolved if rc.constraint.priority is Priority.REQUIRED
        ]

        required_intersection = intersect_isochrones(required_isochrones)
        intersection_summary = summarize_geojson(required_intersection)
        run_id = run_context.run_id if run_context is not None else None
        step_number = run_context.step_number if run_context is not None else None

        if required_intersection is None:
            empty_outcome = classify_outcome(0)
            return SearchResult(
                resolved_constraints=tuple(resolved),
                required_intersection_geojson=None,
                candidates=[],
                outcome=empty_outcome,
                total_matching_transactions=0,
                diagnostics=SearchDiagnostics(
                    run_id=run_id,
                    step_number=step_number,
                    geocodes=tuple(geocode_diags),
                    isochrones=tuple(isochrone_diags),
                    intersection_summary=None,
                    filter_funnel=TransactionFunnel(),
                    outcome=empty_outcome,
                    candidate_count=0,
                    duration_ms=max(0.0, (self._clock() - start) * 1000.0),
                ),
            )

        query_res = call_housing_query(self._housing_repo, required_intersection)
        filter_res = Candidate.from_transactions_with_diagnostics(
            housing_types=criteria.housing_types,
            deals=criteria.deals,
            budget=criteria.budget,
            min_floor_space=criteria.min_floor_space,
            transactions=query_res.transactions,
            raw_record_count=query_res.raw_record_count,
            excluded_precision_none=query_res.excluded_precision_none,
        )
        ranked_candidates = rank_candidates_by_preferred(filter_res.candidates, resolved)

        total_matching = sum(c.transaction_count for c in ranked_candidates)
        outcome = classify_outcome(len(ranked_candidates))

        return SearchResult(
            resolved_constraints=tuple(resolved),
            required_intersection_geojson=required_intersection,
            candidates=ranked_candidates,
            outcome=outcome,
            total_matching_transactions=total_matching,
            diagnostics=SearchDiagnostics(
                run_id=run_id,
                step_number=step_number,
                geocodes=tuple(geocode_diags),
                isochrones=tuple(isochrone_diags),
                intersection_summary=intersection_summary,
                filter_funnel=filter_res.funnel,
                outcome=outcome,
                candidate_count=len(ranked_candidates),
                duration_ms=max(0.0, (self._clock() - start) * 1000.0),
            ),
        )

    def search_with_context(
        self,
        criteria: SearchCriteria,
        *,
        run_context: RunContext | None = None,
    ) -> SearchResult:
        """Execute ``search`` correlated to ``run_context`` (``DiagnosticSearchRunner`` seam)."""
        return self.search(criteria, run_context=run_context)
