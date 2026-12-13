"""Canonical deterministic JSON-safe serialization for OptiHome domain types."""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Mapping, Sequence
from enum import StrEnum
from typing import Any, overload

from optihome.domain.diagnostics import (
    AssessmentDiagnostics,
    ClassificationChoiceDiagnostics,
    ClassifierCallDiagnostics,
    DroppedFieldDiagnostic,
    ErrorDiagnostics,
    FilterCascadeCounts,
    FilterDimensionCounts,
    GeocodeDiagnostics,
    GeoJsonSummary,
    IsochroneDiagnostics,
    LiveListingDiagnostics,
    LLMCallDiagnostics,
    RelaxationDiagnostics,
    RunContext,
    SearchDiagnostics,
    TransactionFunnel,
    TurnDiagnostics,
)
from optihome.domain.inspection import precision_caveat
from optihome.domain.listings import (
    LiveListing,
    LiveListingFetchResult,
    LiveListingsState,
)
from optihome.domain.live_verification import LiveVerificationResult
from optihome.domain.models import (
    Budget,
    Candidate,
    CommuteConstraint,
    Deal,
    GeoPoint,
    HousingType,
    Priority,
    SearchCriteria,
    SortCriterion,
    SortKind,
    TransportMode,
)
from optihome.domain.relaxation import RelaxationAttempt, RelaxationDecision


def _dump_canonical_json(encoded: Any) -> str:
    return json.dumps(
        encoded,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _finite_float(value: float, *, ndigits: int | None = None) -> float:
    if not math.isfinite(value):
        raise ValueError(f"Cannot serialize non-finite float value: {value!r}")
    rounded = round(float(value), ndigits) if ndigits is not None else float(value)
    return 0.0 if rounded == 0.0 else rounded


def _optional_finite_float(value: float | None) -> float | None:
    if value is None or math.isnan(value):
        return None
    return _finite_float(value)


def _mapping_key_str(key: Any) -> str:
    if isinstance(key, StrEnum):
        return str(key.value)
    if isinstance(key, str):
        return key
    raise TypeError(f"Mapping keys must be str or StrEnum, got {type(key).__name__}")


def _sorted_unique_enum_values(items: Sequence[StrEnum] | None) -> list[str] | None:
    if items is None:
        return None
    return sorted({item.value for item in items})


def _serialize_budget(budget: Budget) -> dict[str, Any]:
    return {
        "max_sale_manwon": budget.max_sale,
        "max_deposit_manwon": budget.max_deposit,
        "max_monthly_rent_manwon": budget.max_monthly_rent,
    }


def _serialize_commute_constraint(constraint: CommuteConstraint) -> dict[str, Any]:
    return {
        "label": constraint.label,
        "destination_query": constraint.destination_query,
        "max_travel_minutes": int(constraint.max_travel_minutes),
        "priority": constraint.priority.value,
        "transport_mode": constraint.transport_mode.value,
    }


def _serialize_sort_criterion(criterion: SortCriterion) -> dict[str, Any]:
    return {
        "kind": criterion.kind.value,
        "destination_label": criterion.destination_label,
    }


def _serialize_search_criteria(criteria: SearchCriteria) -> dict[str, Any]:
    return {
        "commute_constraints": [
            _serialize_commute_constraint(c) for c in criteria.commute_constraints
        ],
        "budget": _serialize_budget(criteria.budget),
        "housing_types": _sorted_unique_enum_values(criteria.housing_types),
        "deals": _sorted_unique_enum_values(criteria.deals),
        "min_floor_space_m2": _optional_finite_float(criteria.min_floor_space),
        "sort_criterion": _serialize_sort_criterion(criteria.sort_criterion),
        "include_short_term": bool(criteria.include_short_term),
        "include_partial_unit": bool(criteria.include_partial_unit),
    }


def _serialize_geo_point(point: GeoPoint) -> dict[str, Any]:
    return {
        "lat": _finite_float(point.lat, ndigits=6),
        "lon": _finite_float(point.lon, ndigits=6),
    }


def _serialize_candidate(candidate: Candidate) -> dict[str, Any]:
    return {
        "location_id": int(candidate.location_id),
        "housing_type": candidate.housing_type.value,
        "deal": candidate.deal.value,
        "geocoding_precision": candidate.precision.value,
        "precision_caveat": precision_caveat(candidate.precision),
        "transaction_count": int(candidate.transaction_count),
        "lat": _finite_float(candidate.lat, ndigits=6),
        "lon": _finite_float(candidate.lon, ndigits=6),
        "address": candidate.address,
        "building_name": candidate.building_name,
        "latest_amount_manwon": int(candidate.latest_amount_manwon),
        "latest_monthly_rent_manwon": int(candidate.latest_monthly_rent_manwon),
        "latest_floor_space_m2": _optional_finite_float(candidate.latest_floor_space),
        "latest_contract_date": candidate.latest_contract_date,
        "matched_preferred_commutes": list(candidate.matched_preferred),
        "commute_minutes": {
            label: int(minutes) for label, minutes in sorted(candidate.commute_minutes)
        },
    }


def _serialize_relaxation_decision(decision: RelaxationDecision) -> dict[str, Any]:
    return {
        "action": decision.action.value,
        "mode": decision.mode.value,
    }


def _serialize_relaxation_attempt(attempt: RelaxationAttempt) -> dict[str, Any]:
    return {
        "mode": attempt.mode.value,
        "actions_applied": [a.value for a in attempt.actions_applied],
        "descriptions": list(attempt.descriptions),
        "original_count": int(attempt.original_count),
        "new_count": len(attempt.result.candidates),
        "additional_candidates": int(attempt.additional_candidates),
        "outcome": attempt.result.outcome.value,
        "original_criteria": _serialize_search_criteria(attempt.original_criteria),
        "relaxed_criteria": _serialize_search_criteria(attempt.relaxed_criteria),
    }


def _serialize_run_context(ctx: RunContext) -> dict[str, Any]:
    return {
        "run_id": ctx.run_id,
        "step_number": int(ctx.step_number),
    }


def _serialize_error_diagnostics(err: ErrorDiagnostics) -> dict[str, Any]:
    return {
        "error_type": err.error_type,
        "error_module": err.error_module,
        "message": err.message,
        "traceback": err.traceback,
        "cause_type": err.cause_type,
        "cause_message": err.cause_message,
        "run_id": err.run_id,
        "step_number": err.step_number,
    }


def _serialize_geojson_summary(summary: GeoJsonSummary) -> dict[str, Any]:
    bbox = (
        [_finite_float(coord, ndigits=6) for coord in summary.bbox]
        if summary.bbox is not None
        else None
    )
    return {
        "geometry_type": summary.geometry_type,
        "polygon_count": int(summary.polygon_count),
        "ring_count": int(summary.ring_count),
        "vertex_count": int(summary.vertex_count),
        "bbox": bbox,
    }


def _serialize_filter_dimension_counts(counts: FilterDimensionCounts) -> dict[str, Any]:
    return {
        "housing_type": int(counts.housing_type),
        "deal": int(counts.deal),
        "budget": int(counts.budget),
        "floor_space": int(counts.floor_space),
    }


def _serialize_filter_cascade_counts(cascade: FilterCascadeCounts) -> dict[str, Any]:
    return {
        "input_count": int(cascade.input_count),
        "after_housing_type": int(cascade.after_housing_type),
        "after_deal": int(cascade.after_deal),
        "after_budget": int(cascade.after_budget),
        "after_floor_space": int(cascade.after_floor_space),
        "dropped": _serialize_filter_dimension_counts(cascade.dropped),
    }


def _serialize_transaction_funnel(funnel: TransactionFunnel) -> dict[str, Any]:
    return {
        "raw_record_count": int(funnel.raw_record_count),
        "excluded_precision_none": int(funnel.excluded_precision_none),
        "geocoded_count": int(funnel.geocoded_count),
        "sequential_cascade": _serialize_filter_cascade_counts(funnel.sequential_cascade),
        "independent_failures": _serialize_filter_dimension_counts(funnel.independent_failures),
        "surviving_transaction_count": int(funnel.surviving_transaction_count),
        "candidate_count": int(funnel.candidate_count),
    }


def _serialize_dropped_field(dropped: DroppedFieldDiagnostic) -> dict[str, Any]:
    return {
        "field": dropped.field,
        "raw_value": serialize_domain(dropped.raw_value),
        "reason": dropped.reason,
    }


def _serialize_llm_call_diagnostics(call: LLMCallDiagnostics) -> dict[str, Any]:
    return {
        "operation": call.operation,
        "model": call.model,
        "prompt_payload": serialize_domain(call.prompt_payload),
        "raw_text": call.raw_text,
        "parsed_output": serialize_domain(call.parsed_output),
        "dropped_fields": [_serialize_dropped_field(item) for item in call.dropped_fields],
        "duration_ms": _finite_float(call.duration_ms, ndigits=3),
        "error": _serialize_error_diagnostics(call.error) if call.error is not None else None,
    }


def _serialize_classification_choice(choice: ClassificationChoiceDiagnostics) -> dict[str, Any]:
    return {
        "question": choice.question,
        "choice": choice.choice,
        "confidence": _optional_finite_float(choice.confidence),
        "probabilities": {
            key: _finite_float(prob) for key, prob in sorted(choice.probabilities.items())
        },
    }


def _serialize_classifier_call_diagnostics(call: ClassifierCallDiagnostics) -> dict[str, Any]:
    return {
        "operation": call.operation,
        "model": call.model,
        "input_summary": serialize_domain(call.input_summary),
        "choices": {
            key: _serialize_classification_choice(choice)
            for key, choice in sorted(call.choices.items())
        },
        "duration_ms": _finite_float(call.duration_ms, ndigits=3),
        "error": _serialize_error_diagnostics(call.error) if call.error is not None else None,
    }


def _serialize_geocode_diagnostics(diag: GeocodeDiagnostics) -> dict[str, Any]:
    return {
        "query": diag.query,
        "provider": diag.provider,
        "provider_role": diag.provider_role,
        "cache_hit": bool(diag.cache_hit),
        "found": bool(diag.found),
        "lat": _finite_float(diag.lat, ndigits=6) if diag.lat is not None else None,
        "lon": _finite_float(diag.lon, ndigits=6) if diag.lon is not None else None,
        "duration_ms": _finite_float(diag.duration_ms, ndigits=3),
        "attempted_providers": list(diag.attempted_providers),
    }


def _serialize_isochrone_diagnostics(diag: IsochroneDiagnostics) -> dict[str, Any]:
    return {
        "destination_label": diag.destination_label,
        "destination_query": diag.destination_query,
        "max_travel_minutes": int(diag.max_travel_minutes),
        "transport_mode": serialize_domain(diag.transport_mode),
        "cache_hit": bool(diag.cache_hit),
        "geometry_summary": (
            _serialize_geojson_summary(diag.geometry_summary)
            if diag.geometry_summary is not None
            else None
        ),
        "duration_ms": _finite_float(diag.duration_ms, ndigits=3),
    }


def _serialize_search_diagnostics(diag: SearchDiagnostics) -> dict[str, Any]:
    return {
        "run_id": diag.run_id,
        "step_number": diag.step_number,
        "geocodes": [_serialize_geocode_diagnostics(g) for g in diag.geocodes],
        "isochrones": [_serialize_isochrone_diagnostics(i) for i in diag.isochrones],
        "intersection_summary": (
            _serialize_geojson_summary(diag.intersection_summary)
            if diag.intersection_summary is not None
            else None
        ),
        "filter_funnel": _serialize_transaction_funnel(diag.filter_funnel),
        "outcome": serialize_domain(diag.outcome),
        "candidate_count": int(diag.candidate_count),
        "duration_ms": _finite_float(diag.duration_ms, ndigits=3),
    }


def _serialize_assessment_diagnostics(diag: AssessmentDiagnostics) -> dict[str, Any]:
    return {
        "cache_hit": bool(diag.cache_hit),
        "outcome": serialize_domain(diag.outcome),
        "model": diag.model,
        "raw_text": diag.raw_text,
        "dropped_fields": [_serialize_dropped_field(item) for item in diag.dropped_fields],
        "duration_ms": _finite_float(diag.duration_ms, ndigits=3),
        "error": _serialize_error_diagnostics(diag.error) if diag.error is not None else None,
        "run_id": diag.run_id,
        "step_number": diag.step_number,
        "candidate_key": (
            serialize_domain(diag.candidate_key) if diag.candidate_key is not None else None
        ),
    }


def _serialize_live_listing(listing: LiveListing) -> dict[str, Any]:
    return {
        "article_id": listing.article_id,
        "housing_type": listing.housing_type.value,
        "deal": listing.deal.value,
        "amount_manwon": int(listing.amount_manwon),
        "monthly_rent_manwon": int(listing.monthly_rent_manwon),
        "floor_space_m2": _optional_finite_float(listing.floor_space_m2),
        "floor_info": listing.floor_info,
        "building_name": listing.building_name,
        "complex_id": listing.complex_id,
        "listing_url": listing.listing_url,
        "broker_office": listing.broker_office,
        "feature": listing.feature,
    }


def _serialize_live_listing_fetch_result(result: LiveListingFetchResult) -> dict[str, Any]:
    return {
        "status": result.status.value,
        "listings": [_serialize_live_listing(item) for item in result.listings],
        "fetched_at": result.fetched_at,
        "cache_hit": bool(result.cache_hit),
    }


def _serialize_live_listings_state(state: LiveListingsState) -> dict[str, Any]:
    return {
        "status": state.status.value,
        "listings": [_serialize_live_listing(item) for item in state.listings],
        "total_cached_count": int(state.total_cached_count),
        "fetched_at": state.fetched_at,
        "cache_hit": bool(state.cache_hit),
        "error": state.error,
    }


def _serialize_live_verification_result(result: LiveVerificationResult) -> dict[str, Any]:
    return {
        "verified": [_serialize_candidate(item) for item in result.verified],
        "unverified": [_serialize_candidate(item) for item in result.unverified],
        "unchecked": [_serialize_candidate(item) for item in result.unchecked],
        "scanned_count": int(result.scanned_count),
    }


def _serialize_live_listing_diagnostics(diag: LiveListingDiagnostics) -> dict[str, Any]:
    return {
        "cache_hit": bool(diag.cache_hit),
        "outcome": serialize_domain(diag.outcome),
        "force_refresh": bool(diag.force_refresh),
        "total_fetched_count": int(diag.total_fetched_count),
        "matched_count": int(diag.matched_count) if diag.matched_count is not None else None,
        "complex_id": diag.complex_id,
        "fetched_at": diag.fetched_at,
        "duration_ms": _finite_float(diag.duration_ms, ndigits=3),
        "error": _serialize_error_diagnostics(diag.error) if diag.error is not None else None,
        "run_id": diag.run_id,
        "step_number": diag.step_number,
        "candidate_key": (
            serialize_domain(diag.candidate_key) if diag.candidate_key is not None else None
        ),
    }


def _serialize_relaxation_diagnostics(diag: RelaxationDiagnostics) -> dict[str, Any]:
    return {
        "run_id": diag.run_id,
        "step_number": diag.step_number,
        "classifier_calls": [
            _serialize_classifier_call_diagnostics(c) for c in diag.classifier_calls
        ],
        "prompt_call": (
            _serialize_llm_call_diagnostics(diag.prompt_call)
            if diag.prompt_call is not None
            else None
        ),
        "search_diagnostics": (
            _serialize_search_diagnostics(diag.search_diagnostics)
            if diag.search_diagnostics is not None
            else None
        ),
        "duration_ms": (
            _finite_float(diag.duration_ms, ndigits=3)
            if diag.duration_ms is not None
            else None
        ),
        "error": _serialize_error_diagnostics(diag.error) if diag.error is not None else None,
    }


def _serialize_turn_diagnostics(diag: TurnDiagnostics) -> dict[str, Any]:
    return {
        "run_id": diag.run_id,
        "step_number": int(diag.step_number),
        "llm_calls": [_serialize_llm_call_diagnostics(c) for c in diag.llm_calls],
        "classifier_calls": [
            _serialize_classifier_call_diagnostics(c) for c in diag.classifier_calls
        ],
        "search_diagnostics": (
            _serialize_search_diagnostics(diag.search_diagnostics)
            if diag.search_diagnostics is not None
            else None
        ),
    }


_DomainSerializer = Callable[[Any], dict[str, Any]]
_SERIALIZERS: dict[type[Any], _DomainSerializer] = {
    AssessmentDiagnostics: _serialize_assessment_diagnostics,
    Budget: _serialize_budget,
    Candidate: _serialize_candidate,
    ClassificationChoiceDiagnostics: _serialize_classification_choice,
    ClassifierCallDiagnostics: _serialize_classifier_call_diagnostics,
    CommuteConstraint: _serialize_commute_constraint,
    DroppedFieldDiagnostic: _serialize_dropped_field,
    ErrorDiagnostics: _serialize_error_diagnostics,
    FilterCascadeCounts: _serialize_filter_cascade_counts,
    FilterDimensionCounts: _serialize_filter_dimension_counts,
    GeoJsonSummary: _serialize_geojson_summary,
    GeoPoint: _serialize_geo_point,
    GeocodeDiagnostics: _serialize_geocode_diagnostics,
    IsochroneDiagnostics: _serialize_isochrone_diagnostics,
    LLMCallDiagnostics: _serialize_llm_call_diagnostics,
    LiveListing: _serialize_live_listing,
    LiveListingDiagnostics: _serialize_live_listing_diagnostics,
    LiveListingFetchResult: _serialize_live_listing_fetch_result,
    LiveListingsState: _serialize_live_listings_state,
    LiveVerificationResult: _serialize_live_verification_result,
    RelaxationAttempt: _serialize_relaxation_attempt,
    RelaxationDecision: _serialize_relaxation_decision,
    RelaxationDiagnostics: _serialize_relaxation_diagnostics,
    RunContext: _serialize_run_context,
    SearchCriteria: _serialize_search_criteria,
    SearchDiagnostics: _serialize_search_diagnostics,
    SortCriterion: _serialize_sort_criterion,
    TransactionFunnel: _serialize_transaction_funnel,
    TurnDiagnostics: _serialize_turn_diagnostics,
}


@overload
def serialize_domain(
    value: (
        AssessmentDiagnostics
        | Budget
        | Candidate
        | ClassificationChoiceDiagnostics
        | ClassifierCallDiagnostics
        | CommuteConstraint
        | DroppedFieldDiagnostic
        | ErrorDiagnostics
        | FilterCascadeCounts
        | FilterDimensionCounts
        | GeoJsonSummary
        | GeoPoint
        | GeocodeDiagnostics
        | IsochroneDiagnostics
        | LLMCallDiagnostics
        | LiveListing
        | LiveListingDiagnostics
        | LiveListingFetchResult
        | LiveListingsState
        | LiveVerificationResult
        | RelaxationAttempt
        | RelaxationDecision
        | RelaxationDiagnostics
        | RunContext
        | SearchCriteria
        | SearchDiagnostics
        | SortCriterion
        | TransactionFunnel
        | TurnDiagnostics
    ),
) -> dict[str, Any]: ...


@overload
def serialize_domain(value: StrEnum) -> str: ...


@overload
def serialize_domain(value: Mapping[Any, Any]) -> dict[str, Any]: ...


@overload
def serialize_domain(value: None) -> None: ...


@overload
def serialize_domain(value: Any) -> Any: ...


def serialize_domain(value: Any) -> Any:
    """Convert domain values, enums, mappings, and collections into JSON-safe Python values."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, StrEnum):
        return str(value.value)
    if isinstance(value, str):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return _finite_float(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        raise TypeError(f"Unsupported type for canonical serialization: {type(value).__name__}")

    handler = _SERIALIZERS.get(type(value))
    if handler is not None:
        return handler(value)

    if isinstance(value, Mapping):
        converted = {_mapping_key_str(k): serialize_domain(v) for k, v in value.items()}
        return {k: converted[k] for k in sorted(converted)}

    if isinstance(value, (set, frozenset)):
        items = [serialize_domain(item) for item in value]
        items.sort(key=_dump_canonical_json)
        return items

    if isinstance(value, Sequence):
        return [serialize_domain(item) for item in value]

    raise TypeError(f"Unsupported type for canonical serialization: {type(value).__name__}")


def canonical_json(value: Any) -> str:
    """Serialize ``value`` via ``serialize_domain`` into compact deterministic UTF-8 JSON."""
    return _dump_canonical_json(serialize_domain(value))


def deserialize_search_criteria(data: Mapping[str, Any]) -> SearchCriteria:
    """Reconstruct ``SearchCriteria`` from its canonical ``serialize_domain`` dictionary."""
    commutes = tuple(
        CommuteConstraint(
            label=str(item["label"]),
            destination_query=str(item["destination_query"]),
            max_travel_minutes=int(item["max_travel_minutes"]),
            priority=Priority(item["priority"]),
            transport_mode=TransportMode(item["transport_mode"]),
        )
        for item in data.get("commute_constraints", ())
    )
    budget_data = data.get("budget") or {}
    budget = Budget(
        max_sale=budget_data.get("max_sale_manwon"),
        max_deposit=budget_data.get("max_deposit_manwon"),
        max_monthly_rent=budget_data.get("max_monthly_rent_manwon"),
    )
    raw_housing = data.get("housing_types")
    housing_types = (
        tuple(HousingType(h) for h in raw_housing) if raw_housing is not None else None
    )
    raw_deals = data.get("deals")
    deals = tuple(Deal(d) for d in raw_deals) if raw_deals is not None else None
    raw_floor = data.get("min_floor_space_m2")
    min_floor_space = float(raw_floor) if raw_floor is not None else None

    raw_sort = data.get("sort_criterion")
    if isinstance(raw_sort, Mapping):
        kind = SortKind(raw_sort.get("kind", SortKind.DEFAULT.value))
        raw_dest = raw_sort.get("destination_label")
        dest_label = str(raw_dest) if raw_dest is not None else None
        sort_criterion = SortCriterion(kind=kind, destination_label=dest_label)
    else:
        sort_criterion = SortCriterion.default()

    return SearchCriteria(
        commute_constraints=commutes,
        budget=budget,
        housing_types=housing_types,
        deals=deals,
        min_floor_space=min_floor_space,
        sort_criterion=sort_criterion,
        include_short_term=bool(data.get("include_short_term", False)),
        include_partial_unit=bool(data.get("include_partial_unit", False)),
    )
