"""Pure parsers and building-matching helpers for ``fin.land.naver.com`` JSON payloads."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from optihome.adapters.naver_land.contract import (
    SEARCH_RADIUS_M_BY_HOUSING,
    TRADE_CODE_TO_DEAL,
    build_article_url,
)
from optihome.domain import Candidate, Deal, HousingType, LiveListing

_EARTH_RADIUS_M = 6_371_000.0
_NAME_STRIP_RE = re.compile(r"[\s\-_()\[\]·.,/]+")
_GENERIC_SUFFIX_RE = re.compile(
    r"(아파트|오피스텔|도시형생활주택|도시형|연립주택|연립|다세대주택|다세대|빌라|단지|주상복합)$"
)
_JIBUN_TOKEN_RE = re.compile(r"\b\d+(?:-\d+)?\b")


@dataclass(frozen=True, slots=True)
class NaverComplexMarker:
    """A single building/complex marker returned by ``fin.land`` ``boundedComplexes``."""

    complex_id: str
    name: str
    is_villa: bool
    lat: float
    lon: float
    jibun_address: str = ""
    road_address: str = ""
    total_article_count: int = 0


@dataclass(frozen=True, slots=True)
class ParsedComplexPage:
    """One cursor-paginated page from ``POST /front-api/v1/complex/boundedComplexes``."""

    markers: tuple[NaverComplexMarker, ...]
    has_next: bool
    last_info: list[Any]
    seed: str
    total_count: int


@dataclass(frozen=True, slots=True)
class ParsedArticlePage:
    """One cursor-paginated page from ``POST /front-api/v1/complex/(villa/)article/list``."""

    listings: tuple[LiveListing, ...]
    has_next: bool
    last_info: list[Any]
    seed: str
    total_count: int


def _as_dict(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _validate_fin_envelope(payload: Any) -> tuple[Mapping[str, Any], list[Any]] | None:
    if not isinstance(payload, Mapping):
        return None
    if payload.get("isSuccess") is False:
        return None
    detail_code = str(payload.get("detailCode", "") or "").strip().lower()
    if detail_code and detail_code != "success":
        return None
    result = payload.get("result")
    if not isinstance(result, Mapping):
        return None
    items = result.get("list")
    if not isinstance(items, list):
        return None
    return result, items


def _safe_int(value: Any, *, default: int = 0) -> int:
    if isinstance(value, bool) or value is None:
        return default
    try:
        parsed = int(float(value))
    except (TypeError, ValueError):
        return default
    return parsed


def _won_to_manwon(value: Any) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return 0
    if not math.isfinite(numeric) or numeric <= 0:
        return 0
    return int(numeric) // 10_000


def _parse_positive_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(numeric) or numeric <= 0:
        return None
    return numeric


def parse_bounded_complexes(payload: Any) -> ParsedComplexPage | None:
    """Parse ``POST /front-api/v1/complex/boundedComplexes`` into ``NaverComplexMarker`` rows."""
    validated = _validate_fin_envelope(payload)
    if validated is None:
        return None
    result, items = validated

    markers: list[NaverComplexMarker] = []
    for raw_item in items:
        if not isinstance(raw_item, Mapping):
            continue
        is_villa = str(raw_item.get("type", "") or "").strip().upper() == "VILLA"
        body = _as_dict(raw_item.get("villa") if is_villa else raw_item.get("complex"))
        info = _as_dict(body.get("villaInfo") if is_villa else body.get("complexInfo"))
        complex_id = str(info.get("complexNumber", "") or "").strip()
        if not complex_id:
            continue

        address = _as_dict(info.get("address"))
        coords = _as_dict(address.get("coordinates"))
        lat = _parse_positive_float(coords.get("yCoordinate"))
        lon = _parse_positive_float(coords.get("xCoordinate"))
        if lat is None or lon is None:
            continue

        jibun_parts = [
            str(address.get(key) or "").strip()
            for key in ("city", "division", "sector", "jibun")
        ]
        jibun_address = " ".join(part for part in jibun_parts if part)
        road_address = str(address.get("roadName", "") or "").strip()

        counts = _as_dict(body.get("articleCountInfoDto"))
        total_articles = (
            max(0, _safe_int(counts.get("dealCount")))
            + max(0, _safe_int(counts.get("leaseDepositCount")))
            + max(0, _safe_int(counts.get("leaseMonthlyCount")))
        )
        name = str(info.get("name", "") or "").strip() or f"단지_{complex_id}"

        markers.append(
            NaverComplexMarker(
                complex_id=complex_id,
                name=name,
                is_villa=is_villa,
                lat=lat,
                lon=lon,
                jibun_address=jibun_address,
                road_address=road_address,
                total_article_count=total_articles,
            )
        )

    raw_last_info = result.get("lastInfo")
    return ParsedComplexPage(
        markers=tuple(markers),
        has_next=bool(result.get("hasNextPage")),
        last_info=list(raw_last_info) if isinstance(raw_last_info, list) else [],
        seed=str(result.get("seed", "") or ""),
        total_count=max(0, _safe_int(result.get("totalCount"))),
    )


def _format_building_name(article: Mapping[str, Any]) -> str | None:
    base = str(article.get("articleName") or article.get("complexName") or "").strip()
    dong = str(article.get("dongName") or "").strip()
    if base and dong:
        dong_label = dong if dong.endswith("동") else f"{dong}동"
        if dong_label not in base:
            return f"{base} {dong_label}"
        return base
    if base:
        return base
    if dong:
        return dong if dong.endswith("동") else f"{dong}동"
    return None


def _parse_single_article(
    article: Mapping[str, Any],
    *,
    housing_type: HousingType,
    complex_id: str | None,
) -> LiveListing | None:
    article_id = str(article.get("articleNumber", "") or "").strip()
    if not article_id:
        return None

    trade_code = str(article.get("tradeType", "") or "").strip().upper()
    deal = TRADE_CODE_TO_DEAL.get(trade_code)
    if deal is None:
        return None

    price_info = _as_dict(article.get("priceInfo"))
    if deal is Deal.SALE:
        amount_manwon = _won_to_manwon(price_info.get("dealPrice"))
        monthly_rent_manwon = 0
    elif deal is Deal.JEONSE:
        amount_manwon = _won_to_manwon(price_info.get("warrantyPrice"))
        monthly_rent_manwon = 0
    else:
        amount_manwon = _won_to_manwon(price_info.get("warrantyPrice"))
        monthly_rent_manwon = _won_to_manwon(price_info.get("rentPrice"))

    space_info = _as_dict(article.get("spaceInfo"))
    floor_space_m2 = _parse_positive_float(space_info.get("exclusiveSpace"))
    if floor_space_m2 is None:
        floor_space_m2 = _parse_positive_float(space_info.get("supplySpace"))

    detail = _as_dict(article.get("articleDetail"))
    floor_info = str(detail.get("floorInfo", "") or "").strip()
    feature_raw = str(detail.get("articleFeatureDescription", "") or "").strip()
    feature = feature_raw or None

    broker = _as_dict(article.get("brokerInfo"))
    broker_raw = str(broker.get("brokerageName", "") or "").strip()
    broker_office = broker_raw or None

    resolved_complex_id = (
        complex_id
        or str(article.get("complexNumber", "") or "").strip()
        or None
    )

    return LiveListing(
        article_id=article_id,
        housing_type=housing_type,
        deal=deal,
        amount_manwon=amount_manwon,
        monthly_rent_manwon=monthly_rent_manwon,
        floor_space_m2=floor_space_m2,
        floor_info=floor_info,
        building_name=_format_building_name(article),
        complex_id=resolved_complex_id,
        listing_url=build_article_url(article_id),
        broker_office=broker_office,
        feature=feature,
    )


def parse_article_list(
    payload: Any,
    *,
    housing_type: HousingType,
    complex_id: str | None = None,
) -> ParsedArticlePage | None:
    """Parse ``POST /front-api/v1/complex/(villa/)article/list`` into ``LiveListing`` objects."""
    validated = _validate_fin_envelope(payload)
    if validated is None:
        return None
    result, groups = validated

    listings: list[LiveListing] = []
    seen_ids: set[str] = set()
    for group in groups:
        if not isinstance(group, Mapping):
            continue
        dup = _as_dict(group.get("duplicatedArticleInfo"))
        raw_ads = dup.get("articleInfoList")
        if isinstance(raw_ads, list) and raw_ads:
            ads = raw_ads
        else:
            rep = group.get("representativeArticleInfo")
            ads = [rep] if isinstance(rep, Mapping) else []
        for ad in ads:
            if not isinstance(ad, Mapping):
                continue
            listing = _parse_single_article(
                ad,
                housing_type=housing_type,
                complex_id=complex_id,
            )
            if listing is None or listing.article_id in seen_ids:
                continue
            seen_ids.add(listing.article_id)
            listings.append(listing)

    raw_last_info = result.get("lastInfo")
    return ParsedArticlePage(
        listings=tuple(listings),
        has_next=bool(result.get("hasNextPage")),
        last_info=list(raw_last_info) if isinstance(raw_last_info, list) else [],
        seed=str(result.get("seed", "") or ""),
        total_count=max(0, _safe_int(result.get("totalCount"))),
    )


def haversine_distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute great-circle distance in meters between two WGS84 points."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    )
    return 2.0 * _EARTH_RADIUS_M * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def _normalize_building_name(name: str | None) -> str:
    if not name:
        return ""
    compact = _NAME_STRIP_RE.sub("", name.strip().lower())
    stripped = _GENERIC_SUFFIX_RE.sub("", compact)
    return stripped or compact


def _extract_jibun_tokens(text: str) -> set[str]:
    return {match.group(0) for match in _JIBUN_TOKEN_RE.finditer(text)}


def _name_match_score(candidate_name: str, marker_name: str) -> int:
    if not candidate_name or not marker_name:
        return 0
    if candidate_name == marker_name:
        return 100
    if candidate_name in marker_name or marker_name in candidate_name:
        shorter = min(len(candidate_name), len(marker_name))
        if shorter >= 2:
            return 80
    return 0


def _address_match_score(candidate_address: str, marker: NaverComplexMarker) -> int:
    if not candidate_address:
        return 0
    cand_compact = _NAME_STRIP_RE.sub("", candidate_address.lower())
    if marker.road_address:
        road_compact = _NAME_STRIP_RE.sub("", marker.road_address.lower())
        if len(road_compact) >= 4 and road_compact in cand_compact:
            return 70
    cand_jibun = _extract_jibun_tokens(candidate_address)
    marker_jibun = _extract_jibun_tokens(f"{marker.jibun_address} {marker.name}")
    overlap = cand_jibun & marker_jibun
    if any("-" in tok for tok in overlap):
        return 75
    if overlap:
        return 50
    return 0


def select_matching_complex(
    candidate: Candidate,
    markers: Iterable[NaverComplexMarker],
    *,
    max_distance_m: float | None = None,
) -> NaverComplexMarker | None:
    """Choose the best matching ``NaverComplexMarker`` for ``candidate``, or ``None``."""
    distance_limit = (
        max_distance_m
        if max_distance_m is not None
        else SEARCH_RADIUS_M_BY_HOUSING.get(candidate.housing_type, 200.0)
    )
    cand_norm_name = _normalize_building_name(candidate.building_name)
    best_marker: NaverComplexMarker | None = None
    best_key: tuple[int, float] | None = None

    for marker in markers:
        dist_m = haversine_distance_m(candidate.lat, candidate.lon, marker.lat, marker.lon)
        if dist_m > distance_limit:
            continue

        marker_norm_name = _normalize_building_name(marker.name)
        name_score = _name_match_score(cand_norm_name, marker_norm_name)
        addr_score = _address_match_score(candidate.address, marker)
        proximity_match = not cand_norm_name and dist_m <= 40.0

        if name_score == 0 and addr_score == 0 and not proximity_match:
            continue

        score = max(name_score, addr_score)
        if name_score > 0 and addr_score > 0:
            score += 20
        rank_key = (score, -dist_m)
        if best_key is None or rank_key > best_key:
            best_key = rank_key
            best_marker = marker

    return best_marker
