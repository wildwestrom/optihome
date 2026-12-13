"""Application service orchestrating multi-POI commute and budget search."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from typing import Any

from optihome.adapters.geometry import (
    intersect_isochrones,
    intersect_required_with_preferred,
    rank_candidates_by_preferred,
)
from optihome.app._diagnostics import (
    call_geocoder,
    call_housing_query,
    call_isochrone,
    elapsed_ms,
    emit_diagnostic_trace,
)
from optihome.app.run_logger import RunLogger
from optihome.domain import (
    Candidate,
    GeocodeDiagnostics,
    GeoJsonSummary,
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
        run_logger: RunLogger | None = None,
    ) -> None:
        self._geocoder = geocoder
        self._isochrone_provider = isochrone_provider
        self._housing_repo = housing_repo
        self._clock = clock
        self._run_logger = run_logger

    def _finalize_search(
        self,
        *,
        run_context: RunContext | None,
        start: float,
        resolved: Sequence[ResolvedCommuteConstraint],
        required_intersection_geojson: dict[str, Any] | None,
        preferred_overlap_geojson: dict[str, Any] | None,
        intersection_summary: GeoJsonSummary | None,
        geocodes: Sequence[GeocodeDiagnostics],
        isochrones: Sequence[IsochroneDiagnostics],
        filter_funnel: TransactionFunnel,
        candidates: list[Candidate],
    ) -> SearchResult:
        outcome = classify_outcome(len(candidates))
        diagnostics = SearchDiagnostics(
            run_id=run_context.run_id if run_context is not None else None,
            step_number=run_context.step_number if run_context is not None else None,
            geocodes=tuple(geocodes),
            isochrones=tuple(isochrones),
            intersection_summary=intersection_summary,
            filter_funnel=filter_funnel,
            outcome=outcome,
            candidate_count=len(candidates),
            duration_ms=elapsed_ms(start, self._clock),
        )
        emit_diagnostic_trace(
            self._run_logger,
            run_context,
            event="search_completed",
            diagnostics=diagnostics,
        )
        return SearchResult(
            resolved_constraints=tuple(resolved),
            required_intersection_geojson=required_intersection_geojson,
            candidates=candidates,
            outcome=outcome,
            total_matching_transactions=sum(c.transaction_count for c in candidates),
            diagnostics=diagnostics,
            preferred_overlap_geojson=preferred_overlap_geojson,
        )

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
            geo_res = call_geocoder(
                self._geocoder,
                constraint.destination_query,
                clock=self._clock,
                run_logger=self._run_logger,
                run_context=run_context,
            )
            geocode_diags.append(geo_res.diagnostics)
            destination = geo_res.location
            if destination is None:
                raise DestinationNotFoundError(
                    f"목적지 {constraint.label!r}({constraint.destination_query!r})의 "
                    "위치를 찾지 못했어요.",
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
                run_logger=self._run_logger,
                run_context=run_context,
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
        preferred_isochrones = [
            rc.isochrone_geojson for rc in resolved if rc.constraint.priority is Priority.PREFERRED
        ]

        required_intersection = intersect_isochrones(required_isochrones)
        intersection_summary = summarize_geojson(required_intersection)

        if required_intersection is None:
            return self._finalize_search(
                run_context=run_context,
                start=start,
                resolved=resolved,
                required_intersection_geojson=None,
                preferred_overlap_geojson=None,
                intersection_summary=None,
                geocodes=geocode_diags,
                isochrones=isochrone_diags,
                filter_funnel=TransactionFunnel(),
                candidates=[],
            )

        preferred_overlap = intersect_required_with_preferred(
            required_intersection,
            preferred_isochrones,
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
        return self._finalize_search(
            run_context=run_context,
            start=start,
            resolved=resolved,
            required_intersection_geojson=required_intersection,
            preferred_overlap_geojson=preferred_overlap,
            intersection_summary=intersection_summary,
            geocodes=geocode_diags,
            isochrones=isochrone_diags,
            filter_funnel=filter_res.funnel,
            candidates=ranked_candidates,
        )

    def search_with_context(
        self,
        criteria: SearchCriteria,
        *,
        run_context: RunContext | None = None,
    ) -> SearchResult:
        """Execute ``search`` correlated to ``run_context`` (``DiagnosticSearchRunner`` seam)."""
        return self.search(criteria, run_context=run_context)
