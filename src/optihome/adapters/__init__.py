"""Concrete adapters for external APIs, caching, and the housing database."""

from optihome.adapters.housing_db import HousingDBRepository
from optihome.adapters.naver_geocoder import NaverGeocoder
from optihome.adapters.sqlite_cache import (
    DEFAULT_CACHE_PATH,
    CachedGeocoder,
    CachedIsochroneProvider,
    SqliteApiCache,
    normalize_isochrone_key,
    normalize_query,
)
from optihome.adapters.traveltime_isochrone import TravelTimeIsochroneProvider

__all__ = [
    "DEFAULT_CACHE_PATH",
    "CachedGeocoder",
    "CachedIsochroneProvider",
    "HousingDBRepository",
    "NaverGeocoder",
    "SqliteApiCache",
    "TravelTimeIsochroneProvider",
    "normalize_isochrone_key",
    "normalize_query",
]
