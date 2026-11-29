"""Port interfaces (hexagonal boundaries) for external services and persistence."""

from optihome.ports.classifier import ClassificationError, Classifier
from optihome.ports.geocoder import Geocoder, GeocodingError
from optihome.ports.housing import HousingRepository
from optihome.ports.isochrone import IsochroneError, IsochroneProvider
from optihome.ports.llm import LLMClient, LLMError
from optihome.ports.neighborhood import (
    NeighborhoodAssessmentError,
    NeighborhoodAssessor,
)

__all__ = [
    "ClassificationError",
    "Classifier",
    "Geocoder",
    "GeocodingError",
    "HousingRepository",
    "IsochroneError",
    "IsochroneProvider",
    "LLMClient",
    "LLMError",
    "NeighborhoodAssessmentError",
    "NeighborhoodAssessor",
]
