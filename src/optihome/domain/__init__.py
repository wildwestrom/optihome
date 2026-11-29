"""Pure domain model for OptiHome matching the Lean spec in ``spec/``."""

from optihome.domain.models import (
    MAX_CANDIDATES,
    MIN_CANDIDATES,
    Budget,
    Candidate,
    Deal,
    GeocodedLocation,
    GeoPoint,
    HousingType,
    Precision,
    SearchCriteria,
    SearchOutcome,
    SearchResult,
    Transaction,
    TransportMode,
    classify_outcome,
)

__all__ = [
    "MAX_CANDIDATES",
    "MIN_CANDIDATES",
    "Budget",
    "Candidate",
    "Deal",
    "GeoPoint",
    "GeocodedLocation",
    "HousingType",
    "Precision",
    "SearchCriteria",
    "SearchOutcome",
    "SearchResult",
    "Transaction",
    "TransportMode",
    "classify_outcome",
]
