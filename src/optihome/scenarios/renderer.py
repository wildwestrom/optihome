"""Korean natural-language prompt renderer for procedural housing scenarios."""

from __future__ import annotations

import random
from dataclasses import dataclass

from optihome.domain import (
    Budget,
    CommuteConstraint,
    Deal,
    HousingType,
    Priority,
    SearchCriteria,
    TransportMode,
)
from optihome.scenarios.models import PromptStyle, Workplace, WorkplaceSource

_HOUSING_TERMS: dict[HousingType, tuple[str, ...]] = {
    HousingType.APARTMENT: ("아파트", "아파트 위주", "아팟"),
    HousingType.VILLA: ("빌라", "연립/다세대", "다세대 빌라"),
    HousingType.DETACHED: ("단독주택", "단독/다가구", "다가구주택"),
    HousingType.OFFICETEL: ("오피스텔", "오피"),
}

_HOUSING_CANONICAL: dict[HousingType, str] = {
    HousingType.APARTMENT: "아파트",
    HousingType.VILLA: "빌라",
    HousingType.DETACHED: "단독/다가구",
    HousingType.OFFICETEL: "오피스텔",
}

_DEAL_TERMS: dict[Deal, tuple[str, ...]] = {
    Deal.SALE: ("매매", "자가 매매", "매수"),
    Deal.JEONSE: ("전세", "전셋집"),
    Deal.WOLSE: ("월세", "월셋집"),
}

_TRANSPORT_TERMS: dict[TransportMode, tuple[str, ...]] = {
    TransportMode.PUBLIC_TRANSPORT: ("대중교통", "지하철/버스", "전철이나 버스"),
    TransportMode.DRIVING: ("자가용", "차로", "운전해서"),
    TransportMode.WALKING: ("도보", "걸어서"),
    TransportMode.CYCLING: ("자전거", "따릉이/자전거로"),
}

_M2_UNIT_TOKENS: tuple[str, ...] = ("m^2", "m2", "제곱미터", "제곱")

_GENERAL_FLAVORS: tuple[str, ...] = (
    "신혼집으로 살 곳 찾고 있어요.",
    "이사 준비 중인데 조건 맞는 동네 추천 부탁해요.",
)

_SINGLE_FLAVORS: tuple[str, ...] = (
    "자취할 집 알아보고 있습니다.",
    "혼자 살 원룸/투룸 느낌으로 보고 있어요.",
)

_SAFE_TYPO_SWAPS: tuple[tuple[str, str], ...] = (
    ("추천해주세요", "추천해주세여"),
    ("찾고 있어요", "찾고 잇어요"),
    ("대중교통", "대중교툥"),
    ("출근", "출군"),
    ("알아보고 있어요", "알아보고 잇어요"),
    ("선호합니다", "선호합니당"),
    ("급하게 구해요", "급하게 구해여"),
    ("어디가 나을까요", "어디가 나을가여"),
)


@dataclass(frozen=True, slots=True)
class RenderPlan:
    """Inputs needed to render a natural Korean prompt matching ``criteria``."""

    criteria: SearchCriteria
    workplaces: tuple[Workplace, ...]
    style: PromptStyle
    floor_space_unit: str | None
    pyeong_value: int | None
    excluded_housing_types: tuple[HousingType, ...]
    is_banjeonse: bool
    omitted_units: bool
    colloquial_flavor: bool
    inject_typo: bool


def format_workplace_surface(wp: Workplace, rng: random.Random) -> str:
    """Format a workplace address or landmark into natural Korean text."""
    if wp.source is WorkplaceSource.LANDMARK:
        return wp.query

    short_addr = wp.road_address.removeprefix("서울특별시 ").strip()
    variants = [wp.road_address, f"서울 {short_addr}", short_addr]
    if wp.building_name:
        variants.append(f"{short_addr} {wp.building_name}")
        variants.append(f"{wp.road_address} ({wp.building_name})")
    return rng.choice(variants)


def _format_manwon(amount: int, rng: random.Random, *, omitted_units: bool) -> str:
    eok, rem = divmod(amount, 10_000)
    if eok > 0 and rem == 0:
        return rng.choice((f"{eok}억", f"{eok}억원")) if not omitted_units else f"{eok}억"
    if eok > 0:
        cheon, rest = divmod(rem, 1_000)
        if rest == 0:
            if omitted_units:
                return rng.choice((f"{eok}억{cheon}천", f"{eok}.{cheon}억"))
            return rng.choice((f"{eok}억 {cheon}천만원", f"{eok}억 {rem}만원"))
        return f"{eok}억 {rem}만" if omitted_units else f"{eok}억 {rem:,}만원"
    if omitted_units:
        return f"{amount}"
    return rng.choice((f"{amount:,}만원", f"{amount}만"))


def _render_commute_clause(
    constraint: CommuteConstraint,
    surface_dest: str,
    rng: random.Random,
    *,
    is_first: bool,
    style: PromptStyle,
) -> str:
    mode_phrase = rng.choice(_TRANSPORT_TERMS[constraint.transport_mode])
    minutes = constraint.max_travel_minutes

    if constraint.priority is Priority.PREFERRED:
        templates = (
            f"가능하면 {surface_dest}도 {mode_phrase} {minutes}분 이내면 좋겠어요",
            f"추가로 {surface_dest}까지 {mode_phrase} {minutes}분 안쪽이면 더 좋음",
            f"선호 조건으로 {surface_dest} {mode_phrase} {minutes}분 이내 희망",
        )
        return rng.choice(templates)

    if is_first:
        if style is PromptStyle.TERSE:
            return f"직장 {surface_dest} ({mode_phrase} {minutes}분 이내)"
        templates = (
            f"직장이 {surface_dest}인데 {mode_phrase} {minutes}분 이내로 출근 가능했으면 합니다",
            f"{surface_dest}으로 출근해서 {mode_phrase} {minutes}분 안쪽 거리를 찾고 있어요",
            f"회사가 {surface_dest} 쪽이라 {mode_phrase} {minutes}분 이내 통근이 필수예요",
        )
        return rng.choice(templates)

    if style is PromptStyle.TERSE:
        return f"배우자 직장 {surface_dest} ({mode_phrase} {minutes}분 이내)"
    templates = (
        f"배우자 직장인 {surface_dest}도 {mode_phrase} {minutes}분 이내여야 해요",
        f"같이 사는 사람 회사가 {surface_dest}이라 여기도 {mode_phrase} {minutes}분 안쪽이 필수입니다",
        f"둘째 직장({surface_dest})까지도 {mode_phrase} {minutes}분 이내로 다녀야 합니다",
    )
    return rng.choice(templates)


def _has_batchim(word: str) -> bool:
    if not word:
        return False
    code = ord(word[-1])
    if 0xAC00 <= code <= 0xD7A3:
        return (code - 0xAC00) % 28 != 0
    return False


def _join_korean_or(items: list[str]) -> str:
    if len(items) <= 1:
        return items[0] if items else ""
    particle = "이나 " if _has_batchim(items[0]) else "나 "
    return particle.join(items)


def _render_budget_and_deal_clause(
    deals: tuple[Deal, ...] | None,
    budget: Budget,
    rng: random.Random,
    *,
    is_banjeonse: bool,
    omitted_units: bool,
    style: PromptStyle,
) -> str | None:
    parts: list[str] = []

    if is_banjeonse and budget.max_deposit is not None and budget.max_monthly_rent is not None:
        dep = _format_manwon(budget.max_deposit, rng, omitted_units=omitted_units)
        rent = _format_manwon(budget.max_monthly_rent, rng, omitted_units=omitted_units)
        return rng.choice(
            (
                f"반전세로 보증금 {dep}에 월 {rent} 이하로 보고 있어요",
                f"반전세 희망, 보증금 최대 {dep} / 월세 {rent}까지",
            )
        )

    deal_label = ""
    if deals:
        picked_names = [rng.choice(_DEAL_TERMS[d]) for d in deals]
        deal_label = _join_korean_or(picked_names)

    has_budget = (
        budget.max_sale is not None
        or budget.max_deposit is not None
        or budget.max_monthly_rent is not None
    )
    if not deals and not has_budget:
        return None

    if budget.max_sale is not None:
        sale_str = _format_manwon(budget.max_sale, rng, omitted_units=omitted_units)
        parts.append(f"매매 {sale_str} 이하")

    if budget.max_deposit is not None and budget.max_monthly_rent is not None:
        dep = _format_manwon(budget.max_deposit, rng, omitted_units=omitted_units)
        rent = _format_manwon(budget.max_monthly_rent, rng, omitted_units=omitted_units)
        if omitted_units and style in (PromptStyle.TERSE, PromptStyle.MESSY):
            parts.append(f"월세 {budget.max_deposit}/{budget.max_monthly_rent}")
        else:
            parts.append(f"보증금 {dep} / 월세 {rent} 이하")
    elif budget.max_deposit is not None:
        dep = _format_manwon(budget.max_deposit, rng, omitted_units=omitted_units)
        prefix = "전세" if deals == (Deal.JEONSE,) else "보증금"
        parts.append(f"{prefix} {dep}까지")
    elif budget.max_monthly_rent is not None:
        rent = _format_manwon(budget.max_monthly_rent, rng, omitted_units=omitted_units)
        parts.append(f"월세 {rent} 이내")

    if parts:
        budget_text = ", ".join(parts)
        if deal_label and not any(tok in budget_text for tok in ("매매", "전세", "월세")):
            return f"거래 유형은 {deal_label}이고 예산은 {budget_text}"
        if deal_label and len(deals or ()) > 1:
            return f"{deal_label} 모두 괜찮고 예산은 {budget_text}"
        return f"예산은 {budget_text}"

    return f"거래 유형은 {deal_label} 생각하고 있어요"


def _render_housing_clause(
    housing_types: tuple[HousingType, ...] | None,
    excluded: tuple[HousingType, ...],
    rng: random.Random,
    *,
    style: PromptStyle,
) -> str | None:
    if housing_types is None:
        return None

    if excluded:
        exc_names = ", ".join(_HOUSING_CANONICAL[h] for h in excluded)
        inc_names = ", ".join(_HOUSING_CANONICAL[h] for h in housing_types)
        return rng.choice(
            (
                f"{exc_names}는 싫고 {inc_names} 쪽으로 보고 싶어요",
                f"{exc_names} 제외하고 {inc_names} 중에서 추천해주세요",
                f"{exc_names} 빼고 {inc_names}만 찾습니다",
            )
        )

    names = [
        _HOUSING_CANONICAL[h] if style is PromptStyle.FORMAL else rng.choice(_HOUSING_TERMS[h])
        for h in housing_types
    ]
    joined = ", ".join(names)
    if style is PromptStyle.TERSE:
        return f"유형: {joined}"
    return rng.choice(
        (
            f"주택 유형은 {joined} 선호합니다",
            f"{joined} 위주로 알아보고 있어요",
            f"집은 {joined}였으면 좋겠어요",
        )
    )


def _render_floor_space_clause(
    min_floor_space: float | None,
    floor_space_unit: str | None,
    pyeong_value: int | None,
    rng: random.Random,
    *,
    style: PromptStyle,
) -> str | None:
    if min_floor_space is None or floor_space_unit is None:
        return None

    if floor_space_unit == "pyeong" and pyeong_value is not None:
        if style is PromptStyle.TERSE:
            return f"면적 {pyeong_value}평 이상"
        return rng.choice(
            (
                f"전용 {pyeong_value}평 이상이면 좋겠어요",
                f"최소 {pyeong_value}평은 넘었으면 합니다",
                f"크기는 {pyeong_value}평 이상으로 찾아요",
            )
        )

    unit_token = rng.choice(_M2_UNIT_TOKENS)
    area_num = round(min_floor_space)
    if style is PromptStyle.TERSE:
        return f"전용 {area_num}{unit_token} 이상"
    return rng.choice(
        (
            f"전용면적 {area_num}{unit_token} 이상으로 보고 있어요",
            f"면적은 최소 {area_num}{unit_token} 이상 필요합니다",
            f"{area_num} {unit_token} 이상 되는 집이면 좋겠어요",
        )
    )


def _apply_style_wrapper(
    clauses: list[str],
    style: PromptStyle,
    rng: random.Random,
    *,
    colloquial_flavor: bool,
    allow_single_flavor: bool,
    inject_typo: bool,
) -> tuple[str, bool]:
    if style is PromptStyle.FORMAL:
        opener = rng.choice(("안녕하세요. ", "조건에 맞는 서울 주거지를 찾고 있습니다. ", ""))
        closer = rng.choice((" 추천 부탁드립니다.", " 조건에 맞는 곳 알려주세요.", ""))
        body = ". ".join(clauses)
        text = f"{opener}{body}.{closer}"
    elif style is PromptStyle.CASUAL:
        opener = rng.choice(("서울에서 집 구하는데요, ", "이사 갈 동네 찾고 있어요! ", ""))
        closer = rng.choice((" 괜찮은 곳 추천해주세요!", " 어디가 좋을까요?", ""))
        body = ". ".join(clauses)
        text = f"{opener}{body}.{closer}"
    elif style is PromptStyle.TERSE:
        text = " / ".join(clauses)
    else:  # PromptStyle.MESSY
        sep = rng.choice((" ", ", ", " 그리고 "))
        closer = rng.choice((" 추천해주세요", " 어디가 나을까요..", " 급하게 구해요"))
        text = sep.join(clauses) + closer

    if colloquial_flavor:
        flavors = (
            _GENERAL_FLAVORS + _SINGLE_FLAVORS if allow_single_flavor else _GENERAL_FLAVORS
        )
        text = f"{rng.choice(flavors)} {text}"

    typo_applied = False
    if inject_typo:
        for src, dst in _SAFE_TYPO_SWAPS:
            if src in text:
                text = text.replace(src, dst, 1)
                typo_applied = True
                break

    # Guarantee we never emit the Unicode square-meter symbol.
    return text.replace("㎡", "m^2").strip(), typo_applied


def render_prompt(plan: RenderPlan, rng: random.Random) -> tuple[str, bool]:
    """Render a natural Korean prompt faithful to ``plan.criteria`` and report typo injection."""
    clauses: list[str] = []
    for idx, (constraint, wp) in enumerate(
        zip(plan.criteria.commute_constraints, plan.workplaces, strict=True)
    ):
        surface = format_workplace_surface(wp, rng)
        clauses.append(
            _render_commute_clause(
                constraint,
                surface,
                rng,
                is_first=(idx == 0),
                style=plan.style,
            )
        )

    budget_clause = _render_budget_and_deal_clause(
        plan.criteria.deals,
        plan.criteria.budget,
        rng,
        is_banjeonse=plan.is_banjeonse,
        omitted_units=plan.omitted_units,
        style=plan.style,
    )
    if budget_clause:
        clauses.append(budget_clause)

    housing_clause = _render_housing_clause(
        plan.criteria.housing_types,
        plan.excluded_housing_types,
        rng,
        style=plan.style,
    )
    if housing_clause:
        clauses.append(housing_clause)

    area_clause = _render_floor_space_clause(
        plan.criteria.min_floor_space,
        plan.floor_space_unit,
        plan.pyeong_value,
        rng,
        style=plan.style,
    )
    if area_clause:
        clauses.append(area_clause)

    required_count = sum(
        1 for c in plan.criteria.commute_constraints if c.priority is Priority.REQUIRED
    )
    allow_single_flavor = required_count == 1 and (
        plan.criteria.min_floor_space is None or plan.criteria.min_floor_space < 66.0
    )

    return _apply_style_wrapper(
        clauses,
        plan.style,
        rng,
        colloquial_flavor=plan.colloquial_flavor,
        allow_single_flavor=allow_single_flavor,
        inject_typo=plan.inject_typo,
    )
