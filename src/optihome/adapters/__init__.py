"""Concrete adapters for external APIs, caching, GIS geometry, and the housing database."""

from optihome.adapters.fallback_geocoder import FallbackGeocoder
from optihome.adapters.gemini_llm import DEFAULT_GEMINI_MODEL, GeminiLLMClient
from optihome.adapters.gemini_neighborhood import GeminiNeighborhoodAssessor
from optihome.adapters.geometry import (
    geojson_centroid,
    intersect_isochrones,
    rank_candidates_by_preferred,
)
from optihome.adapters.housing_db import HousingDBRepository
from optihome.adapters.jev_classifier import DEFAULT_JEV_MODEL, JevClassifier
from optihome.adapters.naver_geocoder import NaverGeocoder
from optihome.adapters.naver_land import NaverLandListingProvider
from optihome.adapters.sqlite_cache import (
    DEFAULT_CACHE_PATH,
    CachedGeocoder,
    CachedIsochroneProvider,
    CachedLiveListingProvider,
    CachedNeighborhoodAssessor,
    SqliteApiCache,
    normalize_isochrone_key,
    normalize_live_listings_key,
    normalize_neighborhood_key,
    normalize_query,
)
from optihome.adapters.traveltime_geocoder import TravelTimeGeocoder
from optihome.adapters.traveltime_isochrone import TravelTimeIsochroneProvider

__all__ = [
    "DEFAULT_CACHE_PATH",
    "DEFAULT_GEMINI_MODEL",
    "DEFAULT_JEV_MODEL",
    "CachedGeocoder",
    "CachedIsochroneProvider",
    "CachedLiveListingProvider",
    "CachedNeighborhoodAssessor",
    "FallbackGeocoder",
    "GeminiLLMClient",
    "GeminiNeighborhoodAssessor",
    "HousingDBRepository",
    "JevClassifier",
    "NaverGeocoder",
    "NaverLandListingProvider",
    "SqliteApiCache",
    "TravelTimeGeocoder",
    "TravelTimeIsochroneProvider",
    "geojson_centroid",
    "intersect_isochrones",
    "normalize_isochrone_key",
    "normalize_live_listings_key",
    "normalize_neighborhood_key",
    "normalize_query",
    "rank_candidates_by_preferred",
]
