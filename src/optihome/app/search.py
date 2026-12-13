"""Application service orchestrating multi-POI commute and budget search."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import Any

from optihome.adapters.geometry import (
    annotate_preferred_matches,
    intersect_isochrones,
    intersect_required_with_preferred,
)
from optihome.adapters.traveltime_time_filter import (
    estimate_straight_line_travel_minutes,
)
from optihome.app._diagnostics import (
    call_geocoder,
    call_housing_query,
    call_isochrone,
    elapsed_ms,
    emit_diagnostic_trace,
    emit_trace_event,
)
from optihome.app.live_scan import LiveScanSnapshot, check_candidate_live_listings
from optihome.app.run_logger import RunLogger
from optihome.domain import (
    LIVE_SCAN_CAP,
    MAX_CANDIDATES,
    MIN_CANDIDATES,
    Candidate,
    CandidateKey,
    GeocodeDiagnostics,
    GeoJsonSummary,
    GeoPoint,
    IsochroneDiagnostics,
    LiveCheckStatus,
    LiveListingsState,
    LiveVerificationResult,
    Priority,
    ResolvedCommuteConstraint,
    RunContext,
    SearchCriteria,
    SearchDiagnostics,
    SearchOutcome,
    SearchResult,
    SortCriterion,
    SortKind,
    TransactionFunnel,
    apply_on_demand_live_check,
    candidate_key,
    classify_outcome,
    classify_verified_outcome,
    sort_candidates,
    summarize_geojson,
    verify_live_listings,
)
from optihome.ports import (
    Geocoder,
    HousingRepository,
    IsochroneProvider,
    LiveListingProvider,
    TravelTimeError,
    TravelTimeProvider,
)

# Avoid triggering bulk TravelTime Time Filter lookups on large TOO_MANY result sets
# when the active sort does not require commute durations.
_EAGER_TRAVEL_TIME_CANDIDATE_CAP: int = 50
_MAX_TIME_FILTER_WINDOW_MINUTES: int = 240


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
        travel_time_provider: TravelTimeProvider | None = None,
        live_listing_provider: LiveListingProvider | None = None,
        live_scan_cap: int = LIVE_SCAN_CAP,
        clock: Callable[[], float] = time.perf_counter,
        run_logger: RunLogger | None = None,
    ) -> None:
        if live_scan_cap < 0:
            raise ValueError("live_scan_cap must be non-negative.")
        self._geocoder = geocoder
        self._isochrone_provider = isochrone_provider
        self._housing_repo = housing_repo
        self._travel_time_provider = travel_time_provider
        self._live_listing_provider = live_listing_provider
        self._live_scan_cap = live_scan_cap
        self._clock = clock
        self._run_logger = run_logger

    def _run_live_verification(
        self,
        candidates: Sequence[Candidate],
        criteria: SearchCriteria,
        *,
        target_verified: int = MAX_CANDIDATES,
        scan_cap: int | None = None,
        run_context: RunContext | None = None,
    ) -> tuple[LiveVerificationResult, dict[CandidateKey, LiveListingsState]]:
        """Scan ranked candidates against cached-or-live listings per ``Spec.LiveVerification``."""
        assert self._live_listing_provider is not None
        provider = self._live_listing_provider
        cap = self._live_scan_cap if scan_cap is None else scan_cap
        listings_by_candidate: dict[CandidateKey, LiveListingsState] = {}
        start = self._clock()

        def _check_candidate(candidate: Candidate) -> LiveCheckStatus:
            status, listing_state = check_candidate_live_listings(
                provider,
                candidate,
                criteria,
                run_context=run_context,
                clock=self._clock,
            )
            if listing_state is not None:
                listings_by_candidate[candidate_key(candidate)] = listing_state
            return status

        verification = verify_live_listings(
            _check_candidate,
            candidates,
            target_verified=target_verified,
            scan_cap=cap,
        )
        emit_trace_event(
            self._run_logger,
            run_context,
            event="live_verification_completed",
            payload={
                "scanned_count": verification.scanned_count,
                "verified_count": len(verification.verified),
                "unverified_count": len(verification.unverified),
                "unchecked_count": len(verification.unchecked),
                "dropped_count": (
                    verification.scanned_count
                    - len(verification.verified)
                    - len(verification.unverified)
                ),
            },
            duration_ms=elapsed_ms(start, self._clock),
        )
        return verification, listings_by_candidate

    def _populate_commute_minutes(
        self,
        candidates: Sequence[Candidate],
        resolved: Sequence[ResolvedCommuteConstraint],
        *,
        sort_criterion: SortCriterion,
        previously_estimated: bool = False,
    ) -> tuple[list[Candidate], bool]:
        """Compute per-candidate commute durations via TravelTime Time Filter or fallback.

        When ``sort_criterion.kind`` is ``SHORTEST_COMMUTE``, always produces durations
        (falling back to straight-line distance estimates only if TravelTime is unavailable).
        Otherwise, computes real TravelTime durations eagerly when a provider is wired and
        the candidate set is moderately sized, degrading gracefully without error on failure.
        """
        items = list(candidates)
        if not items or not resolved:
            return items, previously_estimated

        need_commute_sort = sort_criterion.kind is SortKind.SHORTEST_COMMUTE
        if not need_commute_sort and (
            self._travel_time_provider is None
            or len(items) > _EAGER_TRAVEL_TIME_CANDIDATE_CAP
        ):
            return items, previously_estimated

        # Collect existing non-estimated durations so re-sorting avoids redundant lookups
        existing_by_loc: dict[int, dict[str, int]] = {}
        if not previously_estimated:
            for cand in items:
                if cand.commute_minutes and cand.location_id not in existing_by_loc:
                    existing_by_loc[cand.location_id] = dict(cand.commute_minutes)

        unique_origins: dict[int, GeoPoint] = {}
        for cand in items:
            if cand.location_id not in unique_origins:
                unique_origins[cand.location_id] = GeoPoint(lat=cand.lat, lon=cand.lon)

        durations_by_label: dict[str, dict[int, int | None]] = {}
        used_fallback = False

        for rc in resolved:
            label = rc.constraint.label
            known_for_label: dict[int, int | None] = {}
            missing_origins: dict[int, GeoPoint] = {}
            for loc_id, pt in unique_origins.items():
                prior = existing_by_loc.get(loc_id)
                if prior is not None and label in prior:
                    known_for_label[loc_id] = prior[label]
                else:
                    missing_origins[loc_id] = pt

            if missing_origins:
                fetched: dict[int, int | None] | None = None
                if self._travel_time_provider is not None:
                    window_minutes = min(
                        _MAX_TIME_FILTER_WINDOW_MINUTES,
                        max(rc.constraint.max_travel_minutes + 15, 60),
                    )
                    try:
                        fetched = self._travel_time_provider.get_travel_minutes(
                            origins=missing_origins,
                            destination=rc.destination.point,
                            max_travel_minutes=window_minutes,
                            transport_mode=rc.constraint.transport_mode,
                        )
                    except TravelTimeError:
                        fetched = None

                if fetched is None:
                    if not need_commute_sort:
                        return items, previously_estimated
                    used_fallback = True
                    fetched = {
                        loc_id: estimate_straight_line_travel_minutes(
                            pt,
                            rc.destination.point,
                            rc.constraint.transport_mode,
                        )
                        for loc_id, pt in missing_origins.items()
                    }
                known_for_label.update(fetched)

            durations_by_label[label] = known_for_label

        label_order = [rc.constraint.label for rc in resolved]
        annotated: list[Candidate] = []
        for cand in items:
            pairs = tuple(
                (label, minutes)
                for label in label_order
                if (minutes := durations_by_label[label].get(cand.location_id)) is not None
            )
            annotated.append(replace(cand, commute_minutes=pairs))

        return annotated, used_fallback

    @staticmethod
    def _apply_live_verification_to_result(
        result: SearchResult,
        verification: LiveVerificationResult,
        fresh_listings: dict[CandidateKey, LiveListingsState],
        *,
        scan_complete: bool = True,
        commute_minutes_estimated: bool | None = None,
    ) -> SearchResult:
        remaining_pool = verification.remaining_pool
        remaining_keys = {candidate_key(c) for c in remaining_pool}
        merged_listings = {
            k: v
            for k, v in result.live_listings_by_candidate.items()
            if k in remaining_keys
        }
        merged_listings.update(fresh_listings)
        outcome = classify_verified_outcome(verification, scan_complete=scan_complete)
        return replace(
            result,
            candidates=remaining_pool,
            outcome=outcome,
            total_matching_transactions=sum(c.transaction_count for c in remaining_pool),
            commute_minutes_estimated=(
                result.commute_minutes_estimated
                if commute_minutes_estimated is None
                else commute_minutes_estimated
            ),
            live_verification=verification,
            live_listings_by_candidate=merged_listings,
        )

    @staticmethod
    def apply_live_scan_snapshot(
        result: SearchResult,
        snapshot: LiveScanSnapshot,
    ) -> SearchResult:
        """Fold a progressive or completed ``LiveScanSnapshot`` into ``result``."""
        return SearchService._apply_live_verification_to_result(
            result,
            snapshot.verification,
            snapshot.listings_by_candidate,
            scan_complete=snapshot.is_complete,
        )

    @staticmethod
    def apply_on_demand_live_check(
        result: SearchResult,
        candidate: Candidate,
        status: LiveCheckStatus,
        listing_state: LiveListingsState | None = None,
        *,
        scan_complete: bool = True,
    ) -> SearchResult:
        """Fold an on-demand live-listing lookup into ``result`` per ``Spec.LiveVerification``."""
        cand_key = candidate_key(candidate)
        if result.live_verification is None:
            if listing_state is None:
                return result
            updated_map = dict(result.live_listings_by_candidate)
            updated_map[cand_key] = listing_state
            return replace(result, live_listings_by_candidate=updated_map)

        updated_verification = apply_on_demand_live_check(
            result.live_verification,
            candidate,
            status,
        )
        fresh: dict[CandidateKey, LiveListingsState] = {}
        if listing_state is not None and status is not LiveCheckStatus.NO_LISTINGS:
            fresh[cand_key] = listing_state
        return SearchService._apply_live_verification_to_result(
            result,
            updated_verification,
            fresh,
            scan_complete=scan_complete,
        )

    def re_sort_result(
        self,
        result: SearchResult,
        criteria: SearchCriteria,
        *,
        run_live_verification: bool = True,
        run_context: RunContext | None = None,
    ) -> SearchResult:
        """Re-order an existing ``SearchResult`` under ``criteria.sort_criterion``.

        Computes TravelTime durations (or straight-line fallback when unavailable) if
        required by ``shortestCommute`` without re-geocoding, re-fetching isochrones,
        or re-querying the housing database. When live verification is enabled and
        ``run_live_verification`` is True, re-evaluates the newly ranked candidates
        reusing cached Naver Land responses within TTL; otherwise resets
        ``live_verification`` to unchecked for background scanning.
        """
        if not result.candidates:
            return result
        with_durations, estimated = self._populate_commute_minutes(
            result.candidates,
            result.resolved_constraints,
            sort_criterion=criteria.sort_criterion,
            previously_estimated=result.commute_minutes_estimated,
        )
        ordered = sort_candidates(
            criteria.sort_criterion,
            with_durations,
            constraints=criteria.commute_constraints,
        )
        if self._live_listing_provider is None:
            return replace(
                result,
                candidates=ordered,
                commute_minutes_estimated=estimated,
            )

        if not run_live_verification:
            pending_verification = LiveVerificationResult(unchecked=tuple(ordered))
            return replace(
                result,
                candidates=ordered,
                outcome=classify_verified_outcome(pending_verification, scan_complete=False),
                commute_minutes_estimated=estimated,
                live_verification=pending_verification,
            )

        verification, fresh_listings = self._run_live_verification(
            ordered,
            criteria,
            run_context=run_context,
        )
        return self._apply_live_verification_to_result(
            result,
            verification,
            fresh_listings,
            scan_complete=True,
            commute_minutes_estimated=estimated,
        )

    def verify_more_candidates(
        self,
        result: SearchResult,
        criteria: SearchCriteria,
        *,
        batch_target: int = MIN_CANDIDATES,
        scan_cap: int | None = None,
        run_context: RunContext | None = None,
    ) -> SearchResult:
        """Verify an additional batch of ``unchecked`` candidates from ``result``."""
        if (
            self._live_listing_provider is None
            or result.live_verification is None
            or not result.live_verification.unchecked
        ):
            return result

        prev = result.live_verification
        batch, batch_listings = self._run_live_verification(
            prev.unchecked,
            criteria,
            target_verified=batch_target,
            scan_cap=scan_cap,
            run_context=run_context,
        )
        combined = LiveVerificationResult(
            verified=(*prev.verified, *batch.verified),
            unverified=(*prev.unverified, *batch.unverified),
            unchecked=batch.unchecked,
            scanned_count=prev.scanned_count + batch.scanned_count,
        )
        return self._apply_live_verification_to_result(
            result,
            combined,
            batch_listings,
            scan_complete=True,
        )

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
        outcome: SearchOutcome | None = None,
        commute_minutes_estimated: bool = False,
        live_verification: LiveVerificationResult | None = None,
        live_listings_by_candidate: dict[CandidateKey, LiveListingsState] | None = None,
    ) -> SearchResult:
        final_outcome = (
            outcome
            if outcome is not None
            else (
                classify_verified_outcome(live_verification)
                if live_verification is not None
                else classify_outcome(len(candidates))
            )
        )
        diagnostics = SearchDiagnostics(
            run_id=run_context.run_id if run_context is not None else None,
            step_number=run_context.step_number if run_context is not None else None,
            geocodes=tuple(geocodes),
            isochrones=tuple(isochrones),
            intersection_summary=intersection_summary,
            filter_funnel=filter_funnel,
            outcome=final_outcome,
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
            outcome=final_outcome,
            total_matching_transactions=sum(c.transaction_count for c in candidates),
            diagnostics=diagnostics,
            preferred_overlap_geojson=preferred_overlap_geojson,
            commute_minutes_estimated=commute_minutes_estimated,
            live_verification=live_verification,
            live_listings_by_candidate=(
                dict(live_listings_by_candidate)
                if live_listings_by_candidate is not None
                else {}
            ),
        )

    def search(
        self,
        criteria: SearchCriteria,
        *,
        run_live_verification: bool = True,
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
                live_verification=(
                    LiveVerificationResult() if self._live_listing_provider is not None else None
                ),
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
            include_short_term=criteria.include_short_term,
            include_partial_unit=criteria.include_partial_unit,
            raw_record_count=query_res.raw_record_count,
            excluded_precision_none=query_res.excluded_precision_none,
        )
        annotated_candidates = annotate_preferred_matches(filter_res.candidates, resolved)
        with_durations, estimated = self._populate_commute_minutes(
            annotated_candidates,
            resolved,
            sort_criterion=criteria.sort_criterion,
        )
        ranked_candidates = sort_candidates(
            criteria.sort_criterion,
            with_durations,
            constraints=criteria.commute_constraints,
        )
        if self._live_listing_provider is not None:
            if run_live_verification:
                live_verification, live_listings_by_candidate = self._run_live_verification(
                    ranked_candidates,
                    criteria,
                    run_context=run_context,
                )
                final_candidates = live_verification.remaining_pool
                outcome = classify_verified_outcome(live_verification, scan_complete=True)
            else:
                live_verification = LiveVerificationResult(unchecked=tuple(ranked_candidates))
                live_listings_by_candidate = {}
                final_candidates = ranked_candidates
                outcome = classify_verified_outcome(live_verification, scan_complete=False)
        else:
            live_verification = None
            live_listings_by_candidate = {}
            final_candidates = ranked_candidates
            outcome = classify_outcome(len(ranked_candidates))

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
            candidates=final_candidates,
            outcome=outcome,
            commute_minutes_estimated=estimated,
            live_verification=live_verification,
            live_listings_by_candidate=live_listings_by_candidate,
        )

    def search_with_context(
        self,
        criteria: SearchCriteria,
        *,
        run_live_verification: bool = True,
        run_context: RunContext | None = None,
    ) -> SearchResult:
        """Execute ``search`` correlated to ``run_context`` (``DiagnosticSearchRunner`` seam)."""
        return self.search(
            criteria,
            run_live_verification=run_live_verification,
            run_context=run_context,
        )
