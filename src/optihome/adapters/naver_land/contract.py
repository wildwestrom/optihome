"""Pure ``fin.land.naver.com`` front-api URL, header, and request payload builders."""

from __future__ import annotations

import math
from typing import Any

from optihome.domain import Deal, HousingType

HOST_FIN = "https://fin.land.naver.com"
FRONT_API_BASE = f"{HOST_FIN}/front-api/v1"
FRONT_API_BOUNDED_COMPLEXES = f"{FRONT_API_BASE}/complex/boundedComplexes"
FRONT_API_COMPLEX_ARTICLE_LIST = f"{FRONT_API_BASE}/complex/article/list"
FRONT_API_VILLA_ARTICLE_LIST = f"{FRONT_API_BASE}/complex/villa/article/list"

# Same-origin lightweight page used to issue in-browser front-api fetches
# without loading the full map SPA (which triggers ~20 extra requests).
FIN_API_ORIGIN_PAGE = f"{HOST_FIN}/robots.txt"

# Desktop Chromium UA without "HeadlessChrome" (front-api returns 429 to headless UA).
DESKTOP_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36"
)

ALL_TRADE_CODES: tuple[str, ...] = ("A1", "B1", "B2")

TRADE_CODE_TO_DEAL: dict[str, Deal] = {
    "A1": Deal.SALE,
    "B1": Deal.JEONSE,
    "B2": Deal.WOLSE,
}

REAL_ESTATE_TYPES_BY_HOUSING: dict[HousingType, tuple[str, ...]] = {
    HousingType.APARTMENT: ("A01", "A04"),
    HousingType.VILLA: ("A05", "A06", "A07", "C02"),
    HousingType.OFFICETEL: ("A02",),
}

SEARCH_RADIUS_M_BY_HOUSING: dict[HousingType, float] = {
    HousingType.APARTMENT: 350.0,
    HousingType.VILLA: 200.0,
    HousingType.OFFICETEL: 200.0,
}

FIN_COMPLEX_PAGE_SIZE = 30
FIN_COMPLEX_SORT = "ARTICLE_COUNT_DESC"
FIN_ARTICLE_PAGE_SIZE = 30
FIN_ARTICLE_SORT = "RANKING_DESC"

_METERS_PER_DEG_LAT = 111_320.0


def build_bounding_box(lat: float, lon: float, *, radius_m: float) -> dict[str, float]:
    """Compute a small WGS84 bounding box around ``(lat, lon)`` for ``boundedComplexes``."""
    delta_lat = radius_m / _METERS_PER_DEG_LAT
    cos_lat = max(0.01, math.cos(math.radians(lat)))
    delta_lon = radius_m / (_METERS_PER_DEG_LAT * cos_lat)
    return {
        "left": lon - delta_lon,
        "right": lon + delta_lon,
        "top": lat + delta_lat,
        "bottom": lat - delta_lat,
    }


def article_list_url_for_housing_type(
    housing_type: HousingType,
    *,
    is_villa: bool = False,
) -> str:
    """Return the ``fin.land`` article-list endpoint for ``housing_type``."""
    if is_villa or housing_type is HousingType.VILLA:
        return FRONT_API_VILLA_ARTICLE_LIST
    return FRONT_API_COMPLEX_ARTICLE_LIST


def build_article_url(article_id: str) -> str:
    """Return the shareable ``fin.land`` listing URL for ``article_id``."""
    return f"{HOST_FIN}/articles/{article_id.strip()}"


def build_bounded_complexes_body(
    *,
    housing_type: HousingType,
    lat: float,
    lon: float,
    radius_m: float,
    zoom: int = 16,
    last_info: list[Any] | None = None,
    seed: str = "",
    has_article: bool = False,
) -> dict[str, Any]:
    """Build request body for ``POST /front-api/v1/complex/boundedComplexes``."""
    real_estate_types = REAL_ESTATE_TYPES_BY_HOUSING.get(housing_type)
    if not real_estate_types:
        raise ValueError(f"Unsupported housing_type for boundedComplexes: {housing_type}")

    paging: dict[str, Any] = {
        "size": FIN_COMPLEX_PAGE_SIZE,
        "complexSortType": FIN_COMPLEX_SORT,
        "lastInfo": list(last_info or []),
    }
    if seed:
        paging["seed"] = seed

    return {
        "filter": {
            "tradeTypes": list(ALL_TRADE_CODES),
            "realEstateTypes": list(real_estate_types),
            "hasArticle": has_article,
        },
        "boundingBox": build_bounding_box(lat, lon, radius_m=radius_m),
        "precision": zoom,
        "userChannelType": "PC",
        "complexPagingRequest": paging,
    }


def build_article_list_body(
    complex_id: str,
    *,
    last_info: list[Any] | None = None,
    seed: str = "",
    size: int = FIN_ARTICLE_PAGE_SIZE,
) -> dict[str, Any]:
    """Build request body for ``POST /front-api/v1/complex/(villa/)article/list``."""
    clamped_size = max(1, min(FIN_ARTICLE_PAGE_SIZE, size))
    body: dict[str, Any] = {
        "size": clamped_size,
        "complexNumber": complex_id.strip(),
        "tradeTypes": list(ALL_TRADE_CODES),
        "userChannelType": "PC",
        "articleSortType": FIN_ARTICLE_SORT,
        "lastInfo": list(last_info or []),
    }
    if seed:
        body["seed"] = seed
    return body
