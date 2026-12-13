"""Versioned JSON serialization and session handle types for durable ``WizardState`` snapshots."""

from __future__ import annotations

import json
import math
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, TypeVar

from optihome.app.wizard import WizardState
from optihome.domain import (
    Budget,
    Candidate,
    CandidateKey,
    CommuteConstraint,
    Deal,
    GeocodedLocation,
    HousingType,
    LiveListing,
    LiveListingsState,
    LiveListingsStatus,
    LiveVerificationResult,
    NeighborhoodAssessment,
    NeighborhoodAssessmentState,
    NeighborhoodAssessmentStatus,
    Precision,
    Priority,
    QuestionTopic,
    RelaxationAction,
    RelaxationAttempt,
    RelaxationMode,
    RelaxationStatus,
    ResolvedCommuteConstraint,
    SearchCriteria,
    SearchOutcome,
    SearchResult,
    SortCriterion,
    SortKind,
    TransportMode,
)

SCHEMA_VERSION: int = 1
_SESSION_ID_BYTES: int = 6

_EnumT = TypeVar("_EnumT", bound=StrEnum)


class SessionSerializationError(ValueError):
    """Raised when a persisted wizard session payload cannot be parsed or validated."""


@dataclass(frozen=True, slots=True)
class WizardSession:
    """Active wizard session pairing a short URL ``session_id`` with its ``WizardState``."""

    session_id: str
    state: WizardState
    restored: bool


def generate_session_id() -> str:
    """Return a short URL-safe random session identifier (12 lowercase hex characters)."""
    return secrets.token_hex(_SESSION_ID_BYTES)


def _finite_float(value: float, field_name: str) -> float:
    val = float(value)
    if not math.isfinite(val):
        raise SessionSerializationError(f"Field '{field_name}' must be finite, got {value!r}.")
    return 0.0 if val == 0.0 else val


def _optional_finite_float(value: float | None, field_name: str) -> float | None:
    if value is None or math.isnan(value):
        return None
    return _finite_float(value, field_name)


def _require_mapping(value: Any, field_name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise SessionSerializationError(
            f"Expected JSON object for '{field_name}', got {type(value).__name__}."
        )
    return value


def _require_list(value: Any, field_name: str) -> list[Any]:
    if not isinstance(value, list):
        raise SessionSerializationError(
            f"Expected JSON array for '{field_name}', got {type(value).__name__}."
        )
    return value


def _require_str(value: Any, field_name: str, *, non_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise SessionSerializationError(
            f"Expected string for '{field_name}', got {type(value).__name__}."
        )
    if non_empty and not value.strip():
        raise SessionSerializationError(f"Field '{field_name}' must be a non-empty string.")
    return value


def _optional_str(value: Any, field_name: str) -> str | None:
    if value is None:
        return None
    return _require_str(value, field_name)


def _require_int(value: Any, field_name: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise SessionSerializationError(
            f"Expected integer for '{field_name}', got {type(value).__name__}."
        )
    if minimum is not None and value < minimum:
        raise SessionSerializationError(
            f"Field '{field_name}' must be >= {minimum}, got {value}."
        )
    return value


def _optional_int(value: Any, field_name: str, *, minimum: int | None = None) -> int | None:
    if value is None:
        return None
    return _require_int(value, field_name, minimum=minimum)


def _require_float(value: Any, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SessionSerializationError(
            f"Expected number for '{field_name}', got {type(value).__name__}."
        )
    return _finite_float(float(value), field_name)


def _optional_float(value: Any, field_name: str) -> float | None:
    if value is None:
        return None
    return _require_float(value, field_name)


def _require_bool(value: Any, field_name: str) -> bool:
    if not isinstance(value, bool):
        raise SessionSerializationError(
            f"Expected boolean for '{field_name}', got {type(value).__name__}."
        )
    return value


def _require_enum(value: Any, enum_cls: type[_EnumT], field_name: str) -> _EnumT:
    raw = _require_str(value, field_name)
    try:
        return enum_cls(raw)
    except ValueError as exc:
        raise SessionSerializationError(
            f"Invalid {enum_cls.__name__} value for '{field_name}': {raw!r}."
        ) from exc


def _optional_enum(value: Any, enum_cls: type[_EnumT], field_name: str) -> _EnumT | None:
    if value is None:
        return None
    return _require_enum(value, enum_cls, field_name)


def _serialize_commute_constraint(constraint: CommuteConstraint) -> dict[str, Any]:
    return {
        "label": constraint.label,
        "destination_query": constraint.destination_query,
        "max_travel_minutes": int(constraint.max_travel_minutes),
        "priority": constraint.priority.value,
        "transport_mode": constraint.transport_mode.value,
    }


def _deserialize_commute_constraint(raw: Any, field_name: str) -> CommuteConstraint:
    obj = _require_mapping(raw, field_name)
    return CommuteConstraint(
        label=_require_str(obj.get("label"), f"{field_name}.label"),
        destination_query=_require_str(
            obj.get("destination_query"), f"{field_name}.destination_query"
        ),
        max_travel_minutes=_require_int(
            obj.get("max_travel_minutes"), f"{field_name}.max_travel_minutes", minimum=0
        ),
        priority=_require_enum(obj.get("priority"), Priority, f"{field_name}.priority"),
        transport_mode=_require_enum(
            obj.get("transport_mode"), TransportMode, f"{field_name}.transport_mode"
        ),
    )


def _serialize_sort_criterion(criterion: SortCriterion) -> dict[str, Any]:
    return {
        "kind": criterion.kind.value,
        "destination_label": criterion.destination_label,
    }


def _deserialize_sort_criterion(raw: Any, field_name: str) -> SortCriterion:
    if raw is None:
        return SortCriterion.default()
    obj = _require_mapping(raw, field_name)
    kind = _require_enum(obj.get("kind"), SortKind, f"{field_name}.kind")
    dest_label = _optional_str(obj.get("destination_label"), f"{field_name}.destination_label")
    return SortCriterion(kind=kind, destination_label=dest_label)


def _serialize_search_criteria(criteria: SearchCriteria) -> dict[str, Any]:
    return {
        "commute_constraints": [
            _serialize_commute_constraint(c) for c in criteria.commute_constraints
        ],
        "budget": {
            "max_sale": criteria.budget.max_sale,
            "max_deposit": criteria.budget.max_deposit,
            "max_monthly_rent": criteria.budget.max_monthly_rent,
        },
        "housing_types": (
            [h.value for h in criteria.housing_types]
            if criteria.housing_types is not None
            else None
        ),
        "deals": (
            [d.value for d in criteria.deals] if criteria.deals is not None else None
        ),
        "min_floor_space": _optional_finite_float(
            criteria.min_floor_space, "criteria.min_floor_space"
        ),
        "sort_criterion": _serialize_sort_criterion(criteria.sort_criterion),
        "include_short_term": bool(criteria.include_short_term),
        "include_partial_unit": bool(criteria.include_partial_unit),
    }


def _deserialize_search_criteria(raw: Any, field_name: str) -> SearchCriteria:
    obj = _require_mapping(raw, field_name)
    raw_commutes = _require_list(
        obj.get("commute_constraints"), f"{field_name}.commute_constraints"
    )
    commutes = tuple(
        _deserialize_commute_constraint(item, f"{field_name}.commute_constraints[{idx}]")
        for idx, item in enumerate(raw_commutes)
    )
    budget_obj = _require_mapping(obj.get("budget"), f"{field_name}.budget")
    budget = Budget(
        max_sale=_optional_int(budget_obj.get("max_sale"), f"{field_name}.budget.max_sale"),
        max_deposit=_optional_int(
            budget_obj.get("max_deposit"), f"{field_name}.budget.max_deposit"
        ),
        max_monthly_rent=_optional_int(
            budget_obj.get("max_monthly_rent"), f"{field_name}.budget.max_monthly_rent"
        ),
    )

    raw_housing = obj.get("housing_types")
    housing_types = (
        None
        if raw_housing is None
        else tuple(
            _require_enum(item, HousingType, f"{field_name}.housing_types[{idx}]")
            for idx, item in enumerate(_require_list(raw_housing, f"{field_name}.housing_types"))
        )
    )
    raw_deals = obj.get("deals")
    deals = (
        None
        if raw_deals is None
        else tuple(
            _require_enum(item, Deal, f"{field_name}.deals[{idx}]")
            for idx, item in enumerate(_require_list(raw_deals, f"{field_name}.deals"))
        )
    )
    min_floor_space = _optional_float(obj.get("min_floor_space"), f"{field_name}.min_floor_space")
    sort_criterion = _deserialize_sort_criterion(
        obj.get("sort_criterion"), f"{field_name}.sort_criterion"
    )
    raw_include_short_term = obj.get("include_short_term", False)
    if not isinstance(raw_include_short_term, bool):
        raise SessionSerializationError(
            f"Expected bool for '{field_name}.include_short_term', "
            f"got {type(raw_include_short_term).__name__}."
        )
    raw_include_partial_unit = obj.get("include_partial_unit", False)
    if not isinstance(raw_include_partial_unit, bool):
        raise SessionSerializationError(
            f"Expected bool for '{field_name}.include_partial_unit', "
            f"got {type(raw_include_partial_unit).__name__}."
        )
    return SearchCriteria(
        commute_constraints=commutes,
        budget=budget,
        housing_types=housing_types,
        deals=deals,
        min_floor_space=min_floor_space,
        sort_criterion=sort_criterion,
        include_short_term=raw_include_short_term,
        include_partial_unit=raw_include_partial_unit,
    )


def _serialize_geocoded_location(loc: GeocodedLocation) -> dict[str, Any]:
    return {
        "query": loc.query,
        "lat": _finite_float(loc.lat, "destination.lat"),
        "lon": _finite_float(loc.lon, "destination.lon"),
        "road_address": loc.road_address,
        "jibun_address": loc.jibun_address,
    }


def _deserialize_geocoded_location(raw: Any, field_name: str) -> GeocodedLocation:
    obj = _require_mapping(raw, field_name)
    return GeocodedLocation(
        query=_require_str(obj.get("query"), f"{field_name}.query"),
        lat=_require_float(obj.get("lat"), f"{field_name}.lat"),
        lon=_require_float(obj.get("lon"), f"{field_name}.lon"),
        road_address=_require_str(obj.get("road_address", ""), f"{field_name}.road_address"),
        jibun_address=_require_str(obj.get("jibun_address", ""), f"{field_name}.jibun_address"),
    )


def _serialize_resolved_commute(rc: ResolvedCommuteConstraint) -> dict[str, Any]:
    return {
        "constraint": _serialize_commute_constraint(rc.constraint),
        "destination": _serialize_geocoded_location(rc.destination),
        "isochrone_geojson": rc.isochrone_geojson,
    }


def _deserialize_resolved_commute(raw: Any, field_name: str) -> ResolvedCommuteConstraint:
    obj = _require_mapping(raw, field_name)
    geojson = _require_mapping(obj.get("isochrone_geojson"), f"{field_name}.isochrone_geojson")
    return ResolvedCommuteConstraint(
        constraint=_deserialize_commute_constraint(
            obj.get("constraint"), f"{field_name}.constraint"
        ),
        destination=_deserialize_geocoded_location(
            obj.get("destination"), f"{field_name}.destination"
        ),
        isochrone_geojson=dict(geojson),
    )


def _serialize_candidate(cand: Candidate) -> dict[str, Any]:
    return {
        "location_id": int(cand.location_id),
        "housing_type": cand.housing_type.value,
        "deal": cand.deal.value,
        "precision": cand.precision.value,
        "transaction_count": int(cand.transaction_count),
        "lat": _finite_float(cand.lat, "candidate.lat"),
        "lon": _finite_float(cand.lon, "candidate.lon"),
        "address": cand.address,
        "building_name": cand.building_name,
        "latest_amount_manwon": int(cand.latest_amount_manwon),
        "latest_monthly_rent_manwon": int(cand.latest_monthly_rent_manwon),
        "latest_floor_space": _optional_finite_float(
            cand.latest_floor_space, "candidate.latest_floor_space"
        ),
        "latest_contract_date": cand.latest_contract_date,
        "matched_preferred": list(cand.matched_preferred),
        "commute_minutes": [[label, int(minutes)] for label, minutes in cand.commute_minutes],
    }


def _deserialize_commute_minutes(raw: Any, field_name: str) -> tuple[tuple[str, int], ...]:
    if raw is None:
        return ()
    if isinstance(raw, Mapping):
        return tuple(
            (
                _require_str(key, f"{field_name}.key"),
                _require_int(val, f"{field_name}[{key!r}]", minimum=0),
            )
            for key, val in raw.items()
        )
    items = _require_list(raw, field_name)
    out: list[tuple[str, int]] = []
    for idx, entry in enumerate(items):
        pair = _require_list(entry, f"{field_name}[{idx}]")
        if len(pair) != 2:
            raise SessionSerializationError(
                f"Expected 2-element [label, minutes] pair for '{field_name}[{idx}]'."
            )
        out.append(
            (
                _require_str(pair[0], f"{field_name}[{idx}][0]"),
                _require_int(pair[1], f"{field_name}[{idx}][1]", minimum=0),
            )
        )
    return tuple(out)


def _deserialize_candidate(raw: Any, field_name: str) -> Candidate:
    obj = _require_mapping(raw, field_name)
    raw_matched = _require_list(
        obj.get("matched_preferred", []), f"{field_name}.matched_preferred"
    )
    matched = tuple(
        _require_str(item, f"{field_name}.matched_preferred[{idx}]")
        for idx, item in enumerate(raw_matched)
    )
    commute_minutes = _deserialize_commute_minutes(
        obj.get("commute_minutes"), f"{field_name}.commute_minutes"
    )
    return Candidate(
        location_id=_require_int(obj.get("location_id"), f"{field_name}.location_id"),
        housing_type=_require_enum(
            obj.get("housing_type"), HousingType, f"{field_name}.housing_type"
        ),
        deal=_require_enum(obj.get("deal"), Deal, f"{field_name}.deal"),
        precision=_require_enum(obj.get("precision"), Precision, f"{field_name}.precision"),
        transaction_count=_require_int(
            obj.get("transaction_count"), f"{field_name}.transaction_count", minimum=0
        ),
        lat=_require_float(obj.get("lat"), f"{field_name}.lat"),
        lon=_require_float(obj.get("lon"), f"{field_name}.lon"),
        address=_require_str(obj.get("address", ""), f"{field_name}.address"),
        building_name=_optional_str(obj.get("building_name"), f"{field_name}.building_name"),
        latest_amount_manwon=_require_int(
            obj.get("latest_amount_manwon", 0), f"{field_name}.latest_amount_manwon"
        ),
        latest_monthly_rent_manwon=_require_int(
            obj.get("latest_monthly_rent_manwon", 0),
            f"{field_name}.latest_monthly_rent_manwon",
        ),
        latest_floor_space=_optional_float(
            obj.get("latest_floor_space"), f"{field_name}.latest_floor_space"
        ),
        latest_contract_date=_require_str(
            obj.get("latest_contract_date", ""), f"{field_name}.latest_contract_date"
        ),
        matched_preferred=matched,
        commute_minutes=commute_minutes,
    )


def _serialize_live_verification_result(
    result: LiveVerificationResult,
) -> dict[str, Any]:
    return {
        "verified": [_serialize_candidate(c) for c in result.verified],
        "unverified": [_serialize_candidate(c) for c in result.unverified],
        "unchecked": [_serialize_candidate(c) for c in result.unchecked],
        "scanned_count": int(result.scanned_count),
    }


def _deserialize_live_verification_result(
    raw: Any,
    field_name: str,
) -> LiveVerificationResult | None:
    if raw is None:
        return None
    obj = _require_mapping(raw, field_name)
    raw_verified = _require_list(obj.get("verified", []), f"{field_name}.verified")
    raw_unverified = _require_list(obj.get("unverified", []), f"{field_name}.unverified")
    raw_unchecked = _require_list(obj.get("unchecked", []), f"{field_name}.unchecked")
    scanned_count = _require_int(
        obj.get("scanned_count", 0),
        f"{field_name}.scanned_count",
        minimum=0,
    )
    return LiveVerificationResult(
        verified=tuple(
            _deserialize_candidate(item, f"{field_name}.verified[{idx}]")
            for idx, item in enumerate(raw_verified)
        ),
        unverified=tuple(
            _deserialize_candidate(item, f"{field_name}.unverified[{idx}]")
            for idx, item in enumerate(raw_unverified)
        ),
        unchecked=tuple(
            _deserialize_candidate(item, f"{field_name}.unchecked[{idx}]")
            for idx, item in enumerate(raw_unchecked)
        ),
        scanned_count=scanned_count,
    )


def _serialize_live_listings_by_candidate(
    items: Mapping[CandidateKey, LiveListingsState],
) -> list[dict[str, Any]]:
    ordered_keys = sorted(
        items,
        key=lambda k: (int(k[0]), k[1].value, k[2].value),
    )
    return [
        {
            "candidate_key": _serialize_candidate_key(key),
            "state": _serialize_live_listings_state(items[key]),
        }
        for key in ordered_keys
    ]


def _deserialize_live_listings_by_candidate(
    raw: Any,
    field_name: str,
) -> dict[CandidateKey, LiveListingsState]:
    if raw is None:
        return {}
    entries = _require_list(raw, field_name)
    out: dict[CandidateKey, LiveListingsState] = {}
    for idx, entry in enumerate(entries):
        obj = _require_mapping(entry, f"{field_name}[{idx}]")
        key = _deserialize_candidate_key(
            obj.get("candidate_key"),
            f"{field_name}[{idx}].candidate_key",
        )
        if key is None:
            raise SessionSerializationError(
                f"Expected non-null candidate_key for '{field_name}[{idx}].candidate_key'."
            )
        state = _deserialize_live_listings_state(
            obj.get("state"),
            f"{field_name}[{idx}].state",
        )
        out[key] = state
    return out


def _serialize_search_result(result: SearchResult) -> dict[str, Any]:
    return {
        "resolved_constraints": [
            _serialize_resolved_commute(rc) for rc in result.resolved_constraints
        ],
        "required_intersection_geojson": result.required_intersection_geojson,
        "preferred_overlap_geojson": result.preferred_overlap_geojson,
        "candidates": [_serialize_candidate(c) for c in result.candidates],
        "outcome": result.outcome.value,
        "total_matching_transactions": int(result.total_matching_transactions),
        "commute_minutes_estimated": bool(result.commute_minutes_estimated),
        "live_verification": (
            _serialize_live_verification_result(result.live_verification)
            if result.live_verification is not None
            else None
        ),
        "live_listings_by_candidate": _serialize_live_listings_by_candidate(
            result.live_listings_by_candidate
        ),
    }


def _deserialize_search_result(raw: Any, field_name: str) -> SearchResult:
    obj = _require_mapping(raw, field_name)
    raw_resolved = _require_list(
        obj.get("resolved_constraints"), f"{field_name}.resolved_constraints"
    )
    resolved = tuple(
        _deserialize_resolved_commute(item, f"{field_name}.resolved_constraints[{idx}]")
        for idx, item in enumerate(raw_resolved)
    )
    raw_inter = obj.get("required_intersection_geojson")
    intersection = (
        None
        if raw_inter is None
        else dict(_require_mapping(raw_inter, f"{field_name}.required_intersection_geojson"))
    )
    raw_pref_overlap = obj.get("preferred_overlap_geojson")
    preferred_overlap = (
        None
        if raw_pref_overlap is None
        else dict(
            _require_mapping(raw_pref_overlap, f"{field_name}.preferred_overlap_geojson")
        )
    )
    raw_candidates = _require_list(obj.get("candidates"), f"{field_name}.candidates")
    candidates = [
        _deserialize_candidate(item, f"{field_name}.candidates[{idx}]")
        for idx, item in enumerate(raw_candidates)
    ]
    live_verification = _deserialize_live_verification_result(
        obj.get("live_verification"),
        f"{field_name}.live_verification",
    )
    live_listings_by_candidate = _deserialize_live_listings_by_candidate(
        obj.get("live_listings_by_candidate"),
        f"{field_name}.live_listings_by_candidate",
    )
    return SearchResult(
        resolved_constraints=resolved,
        required_intersection_geojson=intersection,
        preferred_overlap_geojson=preferred_overlap,
        candidates=candidates,
        outcome=_require_enum(obj.get("outcome"), SearchOutcome, f"{field_name}.outcome"),
        total_matching_transactions=_require_int(
            obj.get("total_matching_transactions"),
            f"{field_name}.total_matching_transactions",
            minimum=0,
        ),
        diagnostics=None,
        commute_minutes_estimated=_require_bool(
            obj.get("commute_minutes_estimated", False),
            f"{field_name}.commute_minutes_estimated",
        ),
        live_verification=live_verification,
        live_listings_by_candidate=live_listings_by_candidate,
    )


def _serialize_relaxation_attempt(attempt: RelaxationAttempt) -> dict[str, Any]:
    return {
        "original_criteria": _serialize_search_criteria(attempt.original_criteria),
        "relaxed_criteria": _serialize_search_criteria(attempt.relaxed_criteria),
        "actions_applied": [a.value for a in attempt.actions_applied],
        "descriptions": list(attempt.descriptions),
        "mode": attempt.mode.value,
        "result": _serialize_search_result(attempt.result),
        "original_count": int(attempt.original_count),
        "additional_candidates": int(attempt.additional_candidates),
        "run_id": attempt.run_id,
        "step_number": attempt.step_number,
        "duration_ms": _optional_finite_float(attempt.duration_ms, "attempt.duration_ms"),
    }


def _deserialize_relaxation_attempt(raw: Any, field_name: str) -> RelaxationAttempt:
    obj = _require_mapping(raw, field_name)
    raw_actions = _require_list(obj.get("actions_applied"), f"{field_name}.actions_applied")
    actions = tuple(
        _require_enum(item, RelaxationAction, f"{field_name}.actions_applied[{idx}]")
        for idx, item in enumerate(raw_actions)
    )
    raw_descs = _require_list(obj.get("descriptions"), f"{field_name}.descriptions")
    descs = tuple(
        _require_str(item, f"{field_name}.descriptions[{idx}]")
        for idx, item in enumerate(raw_descs)
    )
    return RelaxationAttempt(
        original_criteria=_deserialize_search_criteria(
            obj.get("original_criteria"), f"{field_name}.original_criteria"
        ),
        relaxed_criteria=_deserialize_search_criteria(
            obj.get("relaxed_criteria"), f"{field_name}.relaxed_criteria"
        ),
        actions_applied=actions,
        descriptions=descs,
        mode=_require_enum(obj.get("mode"), RelaxationMode, f"{field_name}.mode"),
        result=_deserialize_search_result(obj.get("result"), f"{field_name}.result"),
        original_count=_require_int(
            obj.get("original_count"), f"{field_name}.original_count", minimum=0
        ),
        additional_candidates=_require_int(
            obj.get("additional_candidates"), f"{field_name}.additional_candidates"
        ),
        run_id=_optional_str(obj.get("run_id"), f"{field_name}.run_id"),
        step_number=_optional_int(
            obj.get("step_number"), f"{field_name}.step_number", minimum=1
        ),
        classifier_calls=(),
        duration_ms=_optional_float(obj.get("duration_ms"), f"{field_name}.duration_ms"),
    )


def _serialize_candidate_key(key: CandidateKey | None) -> list[Any] | None:
    if key is None:
        return None
    loc_id, housing_type, deal = key
    return [int(loc_id), housing_type.value, deal.value]


def _deserialize_candidate_key(raw: Any, field_name: str) -> CandidateKey | None:
    if raw is None:
        return None
    items = _require_list(raw, field_name)
    if len(items) != 3:
        raise SessionSerializationError(
            f"Expected 3-element array for '{field_name}', got length {len(items)}."
        )
    return (
        _require_int(items[0], f"{field_name}[0]"),
        _require_enum(items[1], HousingType, f"{field_name}[1]"),
        _require_enum(items[2], Deal, f"{field_name}[2]"),
    )


def _serialize_neighborhood_assessment_state(
    state: NeighborhoodAssessmentState,
) -> dict[str, Any]:
    assessment_payload = (
        {
            "summary": state.assessment.summary,
            "highlights": list(state.assessment.highlights),
            "concerns": list(state.assessment.concerns),
        }
        if state.assessment is not None
        else None
    )
    return {
        "status": state.status.value,
        "assessment": assessment_payload,
        "error": state.error,
    }


def _deserialize_neighborhood_assessment_state(
    raw: Any, field_name: str
) -> NeighborhoodAssessmentState:
    obj = _require_mapping(raw, field_name)
    status = _require_enum(obj.get("status"), NeighborhoodAssessmentStatus, f"{field_name}.status")
    raw_assessment = obj.get("assessment")
    assessment: NeighborhoodAssessment | None
    if raw_assessment is None:
        assessment = None
    else:
        a_obj = _require_mapping(raw_assessment, f"{field_name}.assessment")
        raw_highlights = _require_list(
            a_obj.get("highlights", []), f"{field_name}.assessment.highlights"
        )
        raw_concerns = _require_list(
            a_obj.get("concerns", []), f"{field_name}.assessment.concerns"
        )
        assessment = NeighborhoodAssessment(
            summary=_require_str(a_obj.get("summary"), f"{field_name}.assessment.summary"),
            highlights=tuple(
                _require_str(item, f"{field_name}.assessment.highlights[{idx}]")
                for idx, item in enumerate(raw_highlights)
            ),
            concerns=tuple(
                _require_str(item, f"{field_name}.assessment.concerns[{idx}]")
                for idx, item in enumerate(raw_concerns)
            ),
        )
    error = _optional_str(obj.get("error"), f"{field_name}.error")
    try:
        return NeighborhoodAssessmentState(status=status, assessment=assessment, error=error)
    except ValueError as exc:
        raise SessionSerializationError(str(exc)) from exc


def _serialize_live_listing(listing: LiveListing) -> dict[str, Any]:
    return {
        "article_id": listing.article_id,
        "housing_type": listing.housing_type.value,
        "deal": listing.deal.value,
        "amount_manwon": int(listing.amount_manwon),
        "monthly_rent_manwon": int(listing.monthly_rent_manwon),
        "floor_space_m2": _optional_finite_float(
            listing.floor_space_m2, "live_listing.floor_space_m2"
        ),
        "floor_info": listing.floor_info,
        "building_name": listing.building_name,
        "complex_id": listing.complex_id,
        "listing_url": listing.listing_url,
        "broker_office": listing.broker_office,
        "feature": listing.feature,
    }


def _deserialize_live_listing(raw: Any, field_name: str) -> LiveListing:
    obj = _require_mapping(raw, field_name)
    try:
        return LiveListing(
            article_id=_require_str(obj.get("article_id"), f"{field_name}.article_id"),
            housing_type=_require_enum(
                obj.get("housing_type"), HousingType, f"{field_name}.housing_type"
            ),
            deal=_require_enum(obj.get("deal"), Deal, f"{field_name}.deal"),
            amount_manwon=_require_int(
                obj.get("amount_manwon"), f"{field_name}.amount_manwon", minimum=0
            ),
            monthly_rent_manwon=_require_int(
                obj.get("monthly_rent_manwon", 0),
                f"{field_name}.monthly_rent_manwon",
                minimum=0,
            ),
            floor_space_m2=_optional_float(
                obj.get("floor_space_m2"), f"{field_name}.floor_space_m2"
            ),
            floor_info=_require_str(obj.get("floor_info", ""), f"{field_name}.floor_info"),
            building_name=_optional_str(
                obj.get("building_name"), f"{field_name}.building_name"
            ),
            complex_id=_optional_str(obj.get("complex_id"), f"{field_name}.complex_id"),
            listing_url=_require_str(obj.get("listing_url", ""), f"{field_name}.listing_url"),
            broker_office=_optional_str(
                obj.get("broker_office"), f"{field_name}.broker_office"
            ),
            feature=_optional_str(obj.get("feature"), f"{field_name}.feature"),
        )
    except ValueError as exc:
        raise SessionSerializationError(str(exc)) from exc


def _serialize_live_listings_state(state: LiveListingsState) -> dict[str, Any]:
    return {
        "status": state.status.value,
        "listings": [_serialize_live_listing(item) for item in state.listings],
        "total_cached_count": int(state.total_cached_count),
        "fetched_at": state.fetched_at,
        "cache_hit": bool(state.cache_hit),
        "error": state.error,
    }


def _deserialize_live_listings_state(raw: Any, field_name: str) -> LiveListingsState:
    obj = _require_mapping(raw, field_name)
    status = _require_enum(obj.get("status"), LiveListingsStatus, f"{field_name}.status")
    raw_listings = _require_list(obj.get("listings", []), f"{field_name}.listings")
    listings = tuple(
        _deserialize_live_listing(item, f"{field_name}.listings[{idx}]")
        for idx, item in enumerate(raw_listings)
    )
    total_cached_count = _require_int(
        obj.get("total_cached_count", 0), f"{field_name}.total_cached_count", minimum=0
    )
    fetched_at = _optional_str(obj.get("fetched_at"), f"{field_name}.fetched_at")
    cache_hit = _require_bool(obj.get("cache_hit", False), f"{field_name}.cache_hit")
    error = _optional_str(obj.get("error"), f"{field_name}.error")
    try:
        return LiveListingsState(
            status=status,
            listings=listings,
            total_cached_count=total_cached_count,
            fetched_at=fetched_at,
            cache_hit=cache_hit,
            error=error,
        )
    except ValueError as exc:
        raise SessionSerializationError(str(exc)) from exc


def serialize_wizard_state(state: WizardState) -> str:
    """Serialize ``WizardState`` into a versioned UTF-8 JSON snapshot string.

    Ephemeral in-memory fields (in-flight ``relaxation_job_id`` and per-turn diagnostic
    traces) are omitted; an in-progress ``RelaxationStatus.RUNNING`` status is normalized
    to ``RelaxationStatus.IDLE`` so restored sessions never stall polling a dead job ID.
    """
    persisted_relax_status = (
        RelaxationStatus.IDLE
        if state.relaxation_status is RelaxationStatus.RUNNING
        else state.relaxation_status
    )
    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "state": {
            "run_id": state.run_id,
            "step_number": int(state.step_number),
            "criteria": _serialize_search_criteria(state.criteria),
            "answered_topics": sorted(topic.value for topic in state.answered_topics),
            "current_topic": (
                state.current_topic.value if state.current_topic is not None else None
            ),
            "current_prompt": state.current_prompt,
            "last_user_text": state.last_user_text,
            "error_message": state.error_message,
            "resolved_outcome": (
                state.resolved_outcome.value if state.resolved_outcome is not None else None
            ),
            "last_result": (
                _serialize_search_result(state.last_result)
                if state.last_result is not None
                else None
            ),
            "locked_relaxations": sorted(action.value for action in state.locked_relaxations),
            "relaxation_status": persisted_relax_status.value,
            "pending_relaxation": (
                _serialize_relaxation_attempt(state.pending_relaxation)
                if state.pending_relaxation is not None
                else None
            ),
            "relaxation_error": state.relaxation_error,
            "selected_candidate_key": _serialize_candidate_key(state.selected_candidate_key),
            "neighborhood_assessment": _serialize_neighborhood_assessment_state(
                state.neighborhood_assessment
            ),
            "live_listings": _serialize_live_listings_state(state.live_listings),
        },
    }
    try:
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise SessionSerializationError(f"Failed to serialize WizardState: {exc}") from exc


def deserialize_wizard_state(payload_json: str) -> WizardState:
    """Deserialize and validate a persisted ``WizardState`` JSON snapshot."""
    try:
        raw_root = json.loads(payload_json)
    except (json.JSONDecodeError, TypeError) as exc:
        raise SessionSerializationError(f"Invalid session JSON: {exc}") from exc

    root = _require_mapping(raw_root, "root")
    version = _require_int(root.get("schema_version"), "schema_version")
    if version != SCHEMA_VERSION:
        raise SessionSerializationError(
            f"Unsupported session schema_version: {version} (expected {SCHEMA_VERSION})."
        )

    obj = _require_mapping(root.get("state"), "state")
    run_id = _require_str(obj.get("run_id"), "state.run_id", non_empty=True)
    step_number = _require_int(obj.get("step_number"), "state.step_number", minimum=1)
    criteria = _deserialize_search_criteria(obj.get("criteria"), "state.criteria")

    raw_answered = _require_list(obj.get("answered_topics"), "state.answered_topics")
    answered_topics = frozenset(
        _require_enum(item, QuestionTopic, f"state.answered_topics[{idx}]")
        for idx, item in enumerate(raw_answered)
    )
    current_topic = _optional_enum(obj.get("current_topic"), QuestionTopic, "state.current_topic")
    current_prompt = _require_str(obj.get("current_prompt"), "state.current_prompt")
    last_user_text = _optional_str(obj.get("last_user_text"), "state.last_user_text")
    error_message = _optional_str(obj.get("error_message"), "state.error_message")
    resolved_outcome = _optional_enum(
        obj.get("resolved_outcome"), SearchOutcome, "state.resolved_outcome"
    )

    raw_last_result = obj.get("last_result")
    last_result = (
        None
        if raw_last_result is None
        else _deserialize_search_result(raw_last_result, "state.last_result")
    )

    raw_locked = _require_list(obj.get("locked_relaxations", []), "state.locked_relaxations")
    locked_relaxations = frozenset(
        _require_enum(item, RelaxationAction, f"state.locked_relaxations[{idx}]")
        for idx, item in enumerate(raw_locked)
    )

    raw_relax_status = _require_enum(
        obj.get("relaxation_status", RelaxationStatus.IDLE.value),
        RelaxationStatus,
        "state.relaxation_status",
    )
    relaxation_status = (
        RelaxationStatus.IDLE
        if raw_relax_status is RelaxationStatus.RUNNING
        else raw_relax_status
    )

    raw_pending = obj.get("pending_relaxation")
    pending_relaxation = (
        None
        if raw_pending is None
        else _deserialize_relaxation_attempt(raw_pending, "state.pending_relaxation")
    )
    if relaxation_status is RelaxationStatus.READY and pending_relaxation is None:
        raise SessionSerializationError(
            "RelaxationStatus.READY requires a non-null pending_relaxation."
        )
    relaxation_error = _optional_str(obj.get("relaxation_error"), "state.relaxation_error")

    selected_candidate_key = _deserialize_candidate_key(
        obj.get("selected_candidate_key"), "state.selected_candidate_key"
    )

    raw_assessment = obj.get("neighborhood_assessment")
    neighborhood_assessment = (
        NeighborhoodAssessmentState()
        if raw_assessment is None
        else _deserialize_neighborhood_assessment_state(
            raw_assessment, "state.neighborhood_assessment"
        )
    )

    raw_live = obj.get("live_listings")
    live_listings = (
        LiveListingsState()
        if raw_live is None
        else _deserialize_live_listings_state(raw_live, "state.live_listings")
    )

    return WizardState(
        criteria=criteria,
        answered_topics=answered_topics,
        current_topic=current_topic,
        current_prompt=current_prompt,
        step_number=step_number,
        last_result=last_result,
        resolved_outcome=resolved_outcome,
        run_id=run_id,
        last_user_text=last_user_text,
        error_message=error_message,
        locked_relaxations=locked_relaxations,
        relaxation_status=relaxation_status,
        relaxation_job_id=None,
        pending_relaxation=pending_relaxation,
        relaxation_error=relaxation_error,
        selected_candidate_key=selected_candidate_key,
        neighborhood_assessment=neighborhood_assessment,
        live_listings=live_listings,
    )
