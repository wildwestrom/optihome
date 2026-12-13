"""Concrete adapters for external APIs, caching, GIS geometry, and the housing database."""

from optihome.adapters._anthropic import (
    DEFAULT_ANTHROPIC_MODEL,
    AnthropicClient,
    AnthropicError,
)
from optihome.adapters._classifier_prompts import summarize_classifier_state
from optihome.adapters._gemini import DEFAULT_GEMINI_MODEL, GeminiClient, GeminiError
from optihome.adapters._llm_backend import (
    DEFAULT_COOLDOWN_SECONDS,
    FallbackGenerativeBackend,
    GenerativeBackend,
    GenerativeBackendError,
    GenerativeBackendFailureKind,
    GenerativeJsonResponse,
    GenerativeTextResponse,
)
from optihome.adapters.anthropic_llm import AnthropicLLMClient
from optihome.adapters.anthropic_neighborhood import AnthropicNeighborhoodAssessor
from optihome.adapters.fallback_geocoder import FallbackGeocoder
from optihome.adapters.fastino_classifier import (
    DEFAULT_FASTINO_MODEL,
    DEFAULT_FASTINO_URL,
    FastinoGlideClassifier,
)
from optihome.adapters.gemini_llm import GeminiLLMClient
from optihome.adapters.gemini_neighborhood import GeminiNeighborhoodAssessor
from optihome.adapters.geometry import (
    annotate_preferred_matches,
    geojson_centroid,
    intersect_isochrones,
    intersect_required_with_preferred,
    rank_candidates_by_preferred,
)
from optihome.adapters.housing_db import HousingDBRepository
from optihome.adapters.jev_classifier import (
    DEFAULT_JEV_MODEL,
    DEFAULT_LIQUID_BASE_URL,
    DEFAULT_LIQUID_MODEL,
    JevClassifier,
    LiquidClassifier,
    SystemOneClassifier,
)
from optihome.adapters.llm_classifier import LLMClassifier
from optihome.adapters.llm_client import StructuredLLMClient
from optihome.adapters.naver_geocoder import NaverGeocoder
from optihome.adapters.naver_land import NaverLandListingProvider
from optihome.adapters.neighborhood_assessor import LLMNeighborhoodAssessor
from optihome.adapters.sqlite_cache import (
    DEFAULT_CACHE_PATH,
    DEFAULT_LIVE_LISTINGS_TTL_SECONDS,
    CachedGeocoder,
    CachedIsochroneProvider,
    CachedLiveListingProvider,
    CachedNeighborhoodAssessor,
    CachedTravelTimeProvider,
    SqliteApiCache,
    normalize_isochrone_key,
    normalize_live_listings_key,
    normalize_neighborhood_key,
    normalize_query,
    normalize_travel_time_key,
)
from optihome.adapters.sqlite_session_store import (
    DEFAULT_SESSION_DB_PATH,
    SESSION_DB_PATH_ENV_VAR,
    SqliteSessionStore,
    resolve_session_db_path,
)
from optihome.adapters.traveltime_geocoder import TravelTimeGeocoder
from optihome.adapters.traveltime_isochrone import TravelTimeIsochroneProvider
from optihome.adapters.traveltime_time_filter import (
    TravelTimeTimeFilterProvider,
    estimate_straight_line_travel_minutes,
    haversine_km,
)

__all__ = [
    "DEFAULT_ANTHROPIC_MODEL",
    "DEFAULT_CACHE_PATH",
    "DEFAULT_COOLDOWN_SECONDS",
    "DEFAULT_FASTINO_MODEL",
    "DEFAULT_FASTINO_URL",
    "DEFAULT_GEMINI_MODEL",
    "DEFAULT_JEV_MODEL",
    "DEFAULT_LIQUID_BASE_URL",
    "DEFAULT_LIQUID_MODEL",
    "DEFAULT_LIVE_LISTINGS_TTL_SECONDS",
    "DEFAULT_SESSION_DB_PATH",
    "SESSION_DB_PATH_ENV_VAR",
    "AnthropicClient",
    "AnthropicError",
    "AnthropicLLMClient",
    "AnthropicNeighborhoodAssessor",
    "CachedGeocoder",
    "CachedIsochroneProvider",
    "CachedLiveListingProvider",
    "CachedNeighborhoodAssessor",
    "CachedTravelTimeProvider",
    "FallbackGenerativeBackend",
    "FallbackGeocoder",
    "FastinoGlideClassifier",
    "GeminiClient",
    "GeminiError",
    "GeminiLLMClient",
    "GeminiNeighborhoodAssessor",
    "GenerativeBackend",
    "GenerativeBackendError",
    "GenerativeBackendFailureKind",
    "GenerativeJsonResponse",
    "GenerativeTextResponse",
    "HousingDBRepository",
    "JevClassifier",
    "LLMClassifier",
    "LLMNeighborhoodAssessor",
    "LiquidClassifier",
    "NaverGeocoder",
    "NaverLandListingProvider",
    "SqliteApiCache",
    "SqliteSessionStore",
    "StructuredLLMClient",
    "SystemOneClassifier",
    "TravelTimeGeocoder",
    "TravelTimeIsochroneProvider",
    "TravelTimeTimeFilterProvider",
    "annotate_preferred_matches",
    "estimate_straight_line_travel_minutes",
    "geojson_centroid",
    "haversine_km",
    "intersect_isochrones",
    "intersect_required_with_preferred",
    "normalize_isochrone_key",
    "normalize_live_listings_key",
    "normalize_neighborhood_key",
    "normalize_query",
    "normalize_travel_time_key",
    "rank_candidates_by_preferred",
    "resolve_session_db_path",
    "summarize_classifier_state",
]
