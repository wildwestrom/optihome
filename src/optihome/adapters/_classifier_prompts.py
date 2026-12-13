"""Shared Korean prompt instructions, option descriptions, and helpers for all Classifier adapters."""

from __future__ import annotations

import math
from typing import Any

from optihome.domain import (
    QuestionTopic,
    RelaxationAction,
    RelaxationMode,
    SearchCriteria,
    serialize_domain,
)

NEXT_TOPIC_INSTRUCTIONS: str = (
    "후보 매물이 너무 많이 남아 있습니다. 사용자의 탐색 범위를 가장 효과적이고 "
    "자연스럽게 좁히기 위해 다음에 질문할 미응답 조건 주제는 무엇인가요?"
)

RELAXATION_ACTION_INSTRUCTIONS: str = (
    "후보 매물이 너무 적게 남아 있습니다. 가장 적은 부담으로 현실적인 대안을 "
    "더 많이 찾기 위해 가장 먼저 완화해야 할 단일 조건은 무엇인가요?"
)

RELAXATION_MODE_INSTRUCTIONS: str = (
    "이 조건 완화를 사용자에게 확인을 요청하여 제안할까요('propose'), "
    "아니면 백그라운드에서 자동 적용할까요('auto_apply')?"
)

TOPIC_DESCRIPTIONS: dict[QuestionTopic, str] = {
    QuestionTopic.COMMUTE: "필수 통근 목적지 및 최대 통근 시간.",
    QuestionTopic.BUDGET: "최대 예산 상한 (매매가, 보증금 또는 월세).",
    QuestionTopic.DEAL: "선호하는 거래 유형 (매매, 전세 또는 월세).",
    QuestionTopic.HOUSING_TYPE: (
        "선호하는 주거 형태 (아파트, 연립·다세대 또는 오피스텔)."
    ),
    QuestionTopic.FLOOR_SPACE: "최소 전용면적 (제곱미터(m²) 또는 평).",
    QuestionTopic.EXTRA_COMMUTE: (
        "추가 필수 또는 선호 통근 목적지 (예: 배우자 직장, 학교, 헬스장, 주요 환승역 등)."
    ),
}

RELAXATION_ACTION_DESCRIPTIONS: dict[RelaxationAction, str] = {
    RelaxationAction.EXPAND_COMMUTE: (
        "필수 통근 조건의 허용 통근 시간을 늘립니다."
    ),
    RelaxationAction.INCREASE_BUDGET: (
        "현재 거래 유형의 최대 예산 상한을 높입니다."
    ),
    RelaxationAction.BROADEN_HOUSING_TYPES: (
        "현재 주거 형태 필터 외의 다른 주거 형태(아파트, 연립·다세대, 오피스텔)를 추가로 포함합니다."
    ),
    RelaxationAction.BROADEN_DEALS: (
        "현재 거래 유형 필터 외의 다른 거래 유형(매매, 전세, 월세)을 추가로 포함합니다."
    ),
    RelaxationAction.LOWER_MIN_FLOOR_SPACE: (
        "최소 전용면적 기준을 낮춥니다."
    ),
}

RELAXATION_MODE_DESCRIPTIONS: dict[RelaxationMode, str] = {
    RelaxationMode.PROPOSE: (
        "조건을 변경하기 전에 사용자에게 확인을 요청합니다 "
        "(예산이나 거래 유형처럼 민감한 변경에 우선 사용)."
    ),
    RelaxationMode.AUTO_APPLY: (
        "부담이 적은 빠른 조정을 위해 백그라운드에서 조건을 자동으로 완화합니다 "
        "(소폭의 통근 시간 연장이나 경미한 필터 확장에 우선 사용)."
    ),
}


def summarize_classifier_state(
    criteria: SearchCriteria,
    candidate_count: int,
    last_user_text: str | None,
) -> dict[str, Any]:
    """Build the canonical serialized state dictionary sent to every classifier adapter."""
    return serialize_domain(
        {
            "candidate_count": candidate_count,
            "last_user_text": last_user_text or "",
            "criteria": criteria,
        }
    )


def as_finite_float(value: Any) -> float | None:
    """Coerce a non-bool numeric value to a finite float, or return ``None``."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        parsed = float(value)
        if math.isfinite(parsed):
            return parsed
    return None


def as_optional_int(value: Any) -> int | None:
    """Coerce a non-bool integer value to ``int``, or return ``None``."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None
