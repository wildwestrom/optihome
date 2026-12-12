"""Pure diagnostic value objects and geometry/error summarization helpers."""

from __future__ import annotations

import math
import traceback as tb_module
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Self

if TYPE_CHECKING:
    from optihome.domain.inspection import CandidateKey, NeighborhoodAssessmentStatus
    from optihome.domain.listings import LiveListingsStatus
    from optihome.domain.models import SearchOutcome, TransportMode


@dataclass(frozen=True, slots=True)
class RunContext:
    """Correlation identifiers propagated across search, LLM, classifier, and worker threads."""

    run_id: str
    step_number: int

    def __post_init__(self) -> None:
        if not self.run_id.strip():
            raise ValueError("run_id must be a non-empty string.")
        if self.step_number < 1:
            raise ValueError("step_number must be at least 1.")


@dataclass(frozen=True, slots=True)
class ErrorDiagnostics:
    """Full exception type, cause chain, and traceback captured before UI error formatting."""

    error_type: str
    error_module: str
    message: str
    traceback: str
    cause_type: str | None = None
    cause_message: str | None = None
    run_id: str | None = None
    step_number: int | None = None

    @classmethod
    def from_exception(
        cls,
        exc: BaseException,
        *,
        run_context: RunContext | None = None,
    ) -> Self:
        """Capture structured type, cause, and traceback metadata from ``exc``."""
        cause = exc.__cause__
        formatted = "".join(tb_module.format_exception(type(exc), exc, exc.__traceback__))
        return cls(
            error_type=type(exc).__qualname__,
            error_module=type(exc).__module__,
            message=str(exc),
            traceback=formatted,
            cause_type=type(cause).__qualname__ if cause is not None else None,
            cause_message=str(cause) if cause is not None else None,
            run_id=run_context.run_id if run_context is not None else None,
            step_number=run_context.step_number if run_context is not None else None,
        )


@dataclass(frozen=True, slots=True)
class GeoJsonSummary:
    """Summarized GeoJSON geometry metrics without raw coordinate arrays."""

    geometry_type: str
    polygon_count: int
    ring_count: int
    vertex_count: int
    bbox: tuple[float, float, float, float] | None


def _accumulate_polygon_coords(
    polygons_coords: Sequence[Any],
    bounds: list[float] | None,
) -> tuple[int, int, int, list[float] | None]:
    poly_count = 0
    ring_count = 0
    vertex_count = 0
    for polygon in polygons_coords:
        if not isinstance(polygon, Sequence) or isinstance(polygon, (str, bytes)) or not polygon:
            continue
        poly_count += 1
        for ring in polygon:
            if not isinstance(ring, Sequence) or isinstance(ring, (str, bytes)):
                continue
            ring_count += 1
            for coord in ring:
                if (
                    not isinstance(coord, Sequence)
                    or isinstance(coord, (str, bytes))
                    or len(coord) < 2
                ):
                    continue
                lon_raw, lat_raw = coord[0], coord[1]
                if (
                    isinstance(lon_raw, bool)
                    or isinstance(lat_raw, bool)
                    or not isinstance(lon_raw, (int, float))
                    or not isinstance(lat_raw, (int, float))
                ):
                    continue
                lon, lat = float(lon_raw), float(lat_raw)
                if not (math.isfinite(lon) and math.isfinite(lat)):
                    continue
                vertex_count += 1
                if bounds is None:
                    bounds = [lon, lat, lon, lat]
                else:
                    bounds[0] = min(bounds[0], lon)
                    bounds[1] = min(bounds[1], lat)
                    bounds[2] = max(bounds[2], lon)
                    bounds[3] = max(bounds[3], lat)
    return poly_count, ring_count, vertex_count, bounds


def _collect_geojson_metrics(
    geojson: Mapping[str, Any],
    bounds: list[float] | None,
) -> tuple[int, int, int, list[float] | None]:
    geom_type = geojson.get("type")
    if geom_type == "Polygon":
        coords = geojson.get("coordinates")
        if not isinstance(coords, Sequence) or isinstance(coords, (str, bytes)) or not coords:
            return 0, 0, 0, bounds
        return _accumulate_polygon_coords([coords], bounds)
    if geom_type == "MultiPolygon":
        coords = geojson.get("coordinates")
        if not isinstance(coords, Sequence) or isinstance(coords, (str, bytes)) or not coords:
            return 0, 0, 0, bounds
        return _accumulate_polygon_coords(coords, bounds)
    if geom_type == "GeometryCollection":
        geoms = geojson.get("geometries")
        if not isinstance(geoms, Sequence) or isinstance(geoms, (str, bytes)):
            return 0, 0, 0, bounds
        total_polys = 0
        total_rings = 0
        total_verts = 0
        for sub in geoms:
            if isinstance(sub, Mapping):
                p, r, v, bounds = _collect_geojson_metrics(sub, bounds)
                total_polys += p
                total_rings += r
                total_verts += v
        return total_polys, total_rings, total_verts, bounds
    return 0, 0, 0, bounds


def summarize_geojson(geojson: Mapping[str, Any] | None) -> GeoJsonSummary | None:
    """Compute polygon/ring/vertex counts and bounding box for a GeoJSON geometry."""
    if geojson is None:
        return None
    geom_type = str(geojson.get("type") or "Unknown")
    poly_count, ring_count, vertex_count, bounds = _collect_geojson_metrics(geojson, None)
    bbox = (
        (bounds[0], bounds[1], bounds[2], bounds[3])
        if bounds is not None
        else None
    )
    return GeoJsonSummary(
        geometry_type=geom_type,
        polygon_count=poly_count,
        ring_count=ring_count,
        vertex_count=vertex_count,
        bbox=bbox,
    )


@dataclass(frozen=True, slots=True)
class FilterDimensionCounts:
    """Transaction counts aligned with the core Spec filter dimensions."""

    housing_type: int = 0
    deal: int = 0
    budget: int = 0
    floor_space: int = 0


@dataclass(frozen=True, slots=True)
class FilterCascadeCounts:
    """Sequential cascade counts in ``Spec.Candidate.fromTransactions`` order."""

    input_count: int = 0
    after_housing_type: int = 0
    after_deal: int = 0
    after_budget: int = 0
    after_floor_space: int = 0

    @property
    def dropped(self) -> FilterDimensionCounts:
        """Return the number of transactions dropped at each sequential stage."""
        return FilterDimensionCounts(
            housing_type=self.input_count - self.after_housing_type,
            deal=self.after_housing_type - self.after_deal,
            budget=self.after_deal - self.after_budget,
            floor_space=self.after_budget - self.after_floor_space,
        )


@dataclass(frozen=True, slots=True)
class TransactionFunnel:
    """Full housing query and ``Candidate.fromTransactions`` filter funnel."""

    raw_record_count: int = 0
    excluded_precision_none: int = 0
    geocoded_count: int = 0
    sequential_cascade: FilterCascadeCounts = field(default_factory=FilterCascadeCounts)
    independent_failures: FilterDimensionCounts = field(default_factory=FilterDimensionCounts)
    surviving_transaction_count: int = 0
    candidate_count: int = 0


@dataclass(frozen=True, slots=True)
class DroppedFieldDiagnostic:
    """Record of a schema field silently dropped or normalized during LLM parsing."""

    field: str
    raw_value: Any
    reason: str


@dataclass(frozen=True, slots=True)
class LLMCallDiagnostics:
    """Diagnostic metadata captured for a single LLM invocation."""

    operation: str
    model: str
    prompt_payload: dict[str, Any] | None
    raw_text: str | None
    parsed_output: Any | None
    dropped_fields: tuple[DroppedFieldDiagnostic, ...] = ()
    duration_ms: float = 0.0
    error: ErrorDiagnostics | None = None
    provider: str | None = None
    attempted_models: tuple[str, ...] = ()
    fallback_reason: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass(frozen=True, slots=True)
class ClassificationChoiceDiagnostics:
    """Per-question decision, confidence, and label probability distribution from a classifier."""

    question: str
    choice: str
    confidence: float | None
    probabilities: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ClassifierCallDiagnostics:
    """Diagnostic metadata captured for a single classifier routing call."""

    operation: str
    model: str
    input_summary: dict[str, Any]
    choices: dict[str, ClassificationChoiceDiagnostics]
    duration_ms: float = 0.0
    error: ErrorDiagnostics | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass(frozen=True, slots=True)
class GeocodeDiagnostics:
    """Diagnostic metadata captured for a geocoding lookup across cache/fallback seams."""

    query: str
    provider: str | None
    provider_role: str | None
    cache_hit: bool
    found: bool
    lat: float | None = None
    lon: float | None = None
    duration_ms: float = 0.0
    attempted_providers: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class IsochroneDiagnostics:
    """Diagnostic metadata captured for an isochrone lookup (geometry summarized, never raw)."""

    destination_label: str
    destination_query: str
    max_travel_minutes: int
    transport_mode: TransportMode
    cache_hit: bool
    geometry_summary: GeoJsonSummary | None
    duration_ms: float = 0.0


@dataclass(frozen=True, slots=True)
class SearchDiagnostics:
    """Correlated end-to-end diagnostic summary for a single ``SearchService.search`` call."""

    run_id: str | None
    step_number: int | None
    geocodes: tuple[GeocodeDiagnostics, ...]
    isochrones: tuple[IsochroneDiagnostics, ...]
    intersection_summary: GeoJsonSummary | None
    filter_funnel: TransactionFunnel
    outcome: SearchOutcome
    candidate_count: int
    duration_ms: float = 0.0


@dataclass(frozen=True, slots=True)
class AssessmentDiagnostics:
    """Diagnostic metadata captured for a qualitative neighborhood assessment."""

    cache_hit: bool
    outcome: NeighborhoodAssessmentStatus
    model: str | None = None
    raw_text: str | None = None
    dropped_fields: tuple[DroppedFieldDiagnostic, ...] = ()
    duration_ms: float = 0.0
    error: ErrorDiagnostics | None = None
    run_id: str | None = None
    step_number: int | None = None
    candidate_key: CandidateKey | None = None
    provider: str | None = None
    attempted_models: tuple[str, ...] = ()
    fallback_reason: str | None = None


@dataclass(frozen=True, slots=True)
class LiveListingDiagnostics:
    """Diagnostic metadata captured for an on-demand live listing lookup."""

    cache_hit: bool
    outcome: LiveListingsStatus
    force_refresh: bool = False
    total_fetched_count: int = 0
    matched_count: int | None = None
    complex_id: str | None = None
    fetched_at: str | None = None
    duration_ms: float = 0.0
    error: ErrorDiagnostics | None = None
    run_id: str | None = None
    step_number: int | None = None
    candidate_key: CandidateKey | None = None


@dataclass(frozen=True, slots=True)
class RelaxationDiagnostics:
    """Correlated diagnostics captured for a background relaxation attempt and prompt."""

    run_id: str | None
    step_number: int | None
    classifier_calls: tuple[ClassifierCallDiagnostics, ...] = ()
    prompt_call: LLMCallDiagnostics | None = None
    search_diagnostics: SearchDiagnostics | None = None
    duration_ms: float | None = None
    error: ErrorDiagnostics | None = None


@dataclass(frozen=True, slots=True)
class TurnDiagnostics:
    """Correlated pipeline diagnostics collected during one wizard turn."""

    run_id: str
    step_number: int
    llm_calls: tuple[LLMCallDiagnostics, ...] = ()
    classifier_calls: tuple[ClassifierCallDiagnostics, ...] = ()
    search_diagnostics: SearchDiagnostics | None = None
