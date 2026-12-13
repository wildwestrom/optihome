"""Port interfaces (hexagonal boundaries) for external services and persistence."""

from optihome.ports.classifier import (
    ClassificationError,
    Classifier,
    DiagnosticClassifier,
    RelaxationClassificationResult,
    TopicClassificationResult,
)
from optihome.ports.geocoder import (
    DiagnosticGeocoder,
    GeocodeLookupResult,
    Geocoder,
    GeocodingError,
)
from optihome.ports.housing import (
    DiagnosticHousingRepository,
    HousingQueryResult,
    HousingRepository,
)
from optihome.ports.isochrone import (
    DiagnosticIsochroneProvider,
    IsochroneError,
    IsochroneLookupResult,
    IsochroneProvider,
)
from optihome.ports.listings import (
    DiagnosticLiveListingProvider,
    LiveListingError,
    LiveListingLookupResult,
    LiveListingProvider,
)
from optihome.ports.llm import DiagnosticLLMClient, LLMCallResult, LLMClient, LLMError
from optihome.ports.neighborhood import (
    DiagnosticNeighborhoodAssessor,
    NeighborhoodAssessmentError,
    NeighborhoodAssessmentResult,
    NeighborhoodAssessor,
)
from optihome.ports.session import SessionStore, SessionStoreError
from optihome.ports.travel_time import TravelTimeError, TravelTimeProvider

__all__ = [
    "ClassificationError",
    "Classifier",
    "DiagnosticClassifier",
    "DiagnosticGeocoder",
    "DiagnosticHousingRepository",
    "DiagnosticIsochroneProvider",
    "DiagnosticLLMClient",
    "DiagnosticLiveListingProvider",
    "DiagnosticNeighborhoodAssessor",
    "GeocodeLookupResult",
    "Geocoder",
    "GeocodingError",
    "HousingQueryResult",
    "HousingRepository",
    "IsochroneError",
    "IsochroneLookupResult",
    "IsochroneProvider",
    "LLMCallResult",
    "LLMClient",
    "LLMError",
    "LiveListingError",
    "LiveListingLookupResult",
    "LiveListingProvider",
    "NeighborhoodAssessmentError",
    "NeighborhoodAssessmentResult",
    "NeighborhoodAssessor",
    "RelaxationClassificationResult",
    "SessionStore",
    "SessionStoreError",
    "TopicClassificationResult",
    "TravelTimeError",
    "TravelTimeProvider",
]
