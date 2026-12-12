"""TypeSafe SDK (Jev) adapter implementing the ``Classifier`` port with no fallback."""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from typesafe_sdk import Choice, TypeSafeClient

from optihome.adapters import _env
from optihome.domain import (
    ClassificationChoiceDiagnostics,
    ClassifierCallDiagnostics,
    ErrorDiagnostics,
    QuestionTopic,
    RelaxationAction,
    RelaxationDecision,
    RelaxationMode,
    SearchCriteria,
    serialize_domain,
)
from optihome.ports import (
    ClassificationError,
    RelaxationClassificationResult,
    TopicClassificationResult,
)

DEFAULT_JEV_MODEL: str = "jev-latest"

_TOPIC_DESCRIPTIONS: dict[QuestionTopic, str] = {
    QuestionTopic.COMMUTE: "필수 통근 목적지 및 최대 통근 시간.",
    QuestionTopic.BUDGET: "최대 예산 상한 (매매가, 보증금 또는 월세).",
    QuestionTopic.DEAL: "선호하는 거래 유형 (매매, 전세 또는 월세).",
    QuestionTopic.HOUSING_TYPE: (
        "선호하는 주거 형태 (아파트, 연립·다세대, 단독·다가구 또는 오피스텔)."
    ),
    QuestionTopic.FLOOR_SPACE: "최소 전용면적 (제곱미터(m²) 또는 평).",
    QuestionTopic.EXTRA_COMMUTE: (
        "추가 필수 또는 선호 통근 목적지 (예: 배우자 직장, 학교, 헬스장, 주요 환승역 등)."
    ),
}

_RELAXATION_ACTION_DESCRIPTIONS: dict[RelaxationAction, str] = {
    RelaxationAction.EXPAND_COMMUTE: (
        "필수 통근 조건의 허용 통근 시간을 늘립니다."
    ),
    RelaxationAction.INCREASE_BUDGET: (
        "현재 거래 유형의 최대 예산 상한을 높입니다."
    ),
    RelaxationAction.BROADEN_HOUSING_TYPES: (
        "현재 주거 형태 필터 외의 다른 주거 형태를 추가로 포함합니다."
    ),
    RelaxationAction.BROADEN_DEALS: (
        "현재 거래 유형 필터 외의 다른 거래 유형(매매, 전세, 월세)을 추가로 포함합니다."
    ),
    RelaxationAction.LOWER_MIN_FLOOR_SPACE: (
        "최소 전용면적 기준을 낮춥니다."
    ),
}

_RELAXATION_MODE_DESCRIPTIONS: dict[RelaxationMode, str] = {
    RelaxationMode.PROPOSE: (
        "조건을 변경하기 전에 사용자에게 확인을 요청합니다 "
        "(예산이나 거래 유형처럼 민감한 변경에 우선 사용)."
    ),
    RelaxationMode.AUTO_APPLY: (
        "부담이 적은 빠른 조정을 위해 백그라운드에서 조건을 자동으로 완화합니다 "
        "(소폭의 통근 시간 연장이나 경미한 필터 확장에 우선 사용)."
    ),
}


def _summarize_state(
    criteria: SearchCriteria,
    candidate_count: int,
    last_user_text: str | None,
) -> dict[str, Any]:
    return serialize_domain(
        {
            "candidate_count": candidate_count,
            "last_user_text": last_user_text or "",
            "criteria": criteria,
        }
    )


def _as_float(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        parsed = float(value)
        if math.isfinite(parsed):
            return parsed
    return None


def _extract_choice_diagnostics(
    question_name: str,
    choice_obj: Any,
) -> ClassificationChoiceDiagnostics:
    selected_value = str(choice_obj.choice)
    confidence = _as_float(getattr(choice_obj, "confidence", None))
    raw_probs = getattr(choice_obj, "probabilities", None)
    probabilities: dict[str, float] = {}
    if isinstance(raw_probs, Mapping):
        for key, val in raw_probs.items():
            parsed_prob = _as_float(val)
            if parsed_prob is not None:
                probabilities[str(key)] = parsed_prob
    return ClassificationChoiceDiagnostics(
        question=question_name,
        choice=selected_value,
        confidence=confidence,
        probabilities=probabilities,
    )


class JevClassifier:
    """``Classifier`` backed by TypeSafe SDK's Jev model (no heuristic fallback)."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str = DEFAULT_JEV_MODEL,
        client_factory: Callable[[], Any] | None = None,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._explicit_api_key = api_key
        self._model = model
        self._client_factory = client_factory
        self._clock = clock

    @property
    def model(self) -> str:
        """Return the configured Jev model identifier."""
        return self._model

    def _get_client(self) -> Any:
        if self._client_factory is not None:
            return self._client_factory()
        api_key = _env.resolve_env_value("TYPESAFE_API_KEY", self._explicit_api_key)
        if not api_key:
            raise ClassificationError("TypeSafe API 키(TYPESAFE_API_KEY)가 설정되지 않았습니다.")
        return TypeSafeClient(api_key=api_key, model=self._model)

    def _classification_error(
        self,
        *,
        message: str,
        operation: str,
        state: dict[str, Any],
        duration_ms: float,
        exc: BaseException | None = None,
        choices: dict[str, ClassificationChoiceDiagnostics] | None = None,
    ) -> ClassificationError:
        err_obj = exc if exc is not None else ClassificationError(message)
        diag = ClassifierCallDiagnostics(
            operation=operation,
            model=self._model,
            input_summary=state,
            choices=choices if choices is not None else {},
            duration_ms=duration_ms,
            error=ErrorDiagnostics.from_exception(err_obj),
        )
        return ClassificationError(message, diagnostics=diag)

    def _invoke_system_one(
        self,
        *,
        operation: str,
        failure_label: str,
        state: dict[str, Any],
        questions: dict[str, Any],
    ) -> tuple[Any, float]:
        start = self._clock()
        try:
            with self._get_client() as client:
                response = client.system_one(
                    state=state,
                    questions=questions,
                    model=self._model,
                )
        except ClassificationError as exc:
            if exc.diagnostics is not None:
                raise
            duration_ms = max(0.0, (self._clock() - start) * 1000.0)
            raise self._classification_error(
                message=str(exc),
                operation=operation,
                state=state,
                duration_ms=duration_ms,
                exc=exc,
            ) from exc.__cause__
        except Exception as exc:
            duration_ms = max(0.0, (self._clock() - start) * 1000.0)
            raise self._classification_error(
                message=f"Jev {failure_label} 요청에 실패했습니다: {exc}",
                operation=operation,
                state=state,
                duration_ms=duration_ms,
                exc=exc,
            ) from exc
        duration_ms = max(0.0, (self._clock() - start) * 1000.0)
        return response, duration_ms

    def choose_next_topic_with_diagnostics(
        self,
        *,
        available_topics: Sequence[QuestionTopic],
        criteria: SearchCriteria,
        candidate_count: int,
        last_user_text: str | None = None,
    ) -> TopicClassificationResult:
        """Select the best next topic alongside confidence and per-label probabilities."""
        if not available_topics:
            raise ValueError("available_topics must be non-empty.")

        criteria_map: dict[str, str] = {
            topic.value: _TOPIC_DESCRIPTIONS[topic] for topic in available_topics
        }
        state = _summarize_state(criteria, candidate_count, last_user_text)
        question = Choice(
            instructions=(
                "후보 매물이 너무 많이 남아 있습니다. 사용자의 탐색 범위를 가장 효과적이고 "
                "자연스럽게 좁히기 위해 다음에 질문할 미응답 조건 주제는 무엇인가요?"
            ),
            criteria=criteria_map,
        )

        response, duration_ms = self._invoke_system_one(
            operation="choose_next_topic",
            failure_label="주제 분류",
            state=state,
            questions={"next_topic": question},
        )

        try:
            choice_obj = response.choices["next_topic"]
            selected_value = choice_obj.choice
            choice_diag = _extract_choice_diagnostics("next_topic", choice_obj)
        except (AttributeError, KeyError, TypeError) as exc:
            raise self._classification_error(
                message=f"Jev가 예상치 못한 응답 구조를 반환했습니다: {exc}",
                operation="choose_next_topic",
                state=state,
                duration_ms=duration_ms,
                exc=exc,
            ) from exc

        choices = {"next_topic": choice_diag}
        allowed_by_value = {topic.value: topic for topic in available_topics}
        if selected_value not in allowed_by_value:
            raise self._classification_error(
                message=(
                    f"Jev가 허용된 주제 목록({sorted(allowed_by_value)})에 없는 "
                    f"주제 {selected_value!r}를 반환했습니다."
                ),
                operation="choose_next_topic",
                state=state,
                duration_ms=duration_ms,
                choices=choices,
            )
        return TopicClassificationResult(
            topic=allowed_by_value[selected_value],
            diagnostics=ClassifierCallDiagnostics(
                operation="choose_next_topic",
                model=self._model,
                input_summary=state,
                choices=choices,
                duration_ms=duration_ms,
            ),
        )

    def choose_next_topic(
        self,
        *,
        available_topics: Sequence[QuestionTopic],
        criteria: SearchCriteria,
        candidate_count: int,
        last_user_text: str | None = None,
    ) -> QuestionTopic:
        """Select the best next unanswered topic from ``available_topics`` via Jev."""
        return self.choose_next_topic_with_diagnostics(
            available_topics=available_topics,
            criteria=criteria,
            candidate_count=candidate_count,
            last_user_text=last_user_text,
        ).topic

    def choose_relaxation_with_diagnostics(
        self,
        *,
        available_actions: Sequence[RelaxationAction],
        criteria: SearchCriteria,
        candidate_count: int,
        last_user_text: str | None = None,
    ) -> RelaxationClassificationResult:
        """Select the best ``RelaxationAction`` and ``RelaxationMode`` with full probabilities."""
        if not available_actions:
            raise ValueError("available_actions must be non-empty.")

        action_criteria: dict[str, str] = {
            action.value: _RELAXATION_ACTION_DESCRIPTIONS[action] for action in available_actions
        }
        mode_criteria: dict[str, str] = {
            mode.value: _RELAXATION_MODE_DESCRIPTIONS[mode] for mode in RelaxationMode
        }
        state = _summarize_state(criteria, candidate_count, last_user_text)

        action_question = Choice(
            instructions=(
                "후보 매물이 너무 적게 남아 있습니다. 가장 적은 부담으로 현실적인 대안을 "
                "더 많이 찾기 위해 가장 먼저 완화해야 할 단일 조건은 무엇인가요?"
            ),
            criteria=action_criteria,
        )
        mode_question = Choice(
            instructions=(
                "이 조건 완화를 사용자에게 확인을 요청하여 제안할까요('propose'), "
                "아니면 백그라운드에서 자동 적용할까요('auto_apply')?"
            ),
            criteria=mode_criteria,
        )

        response, duration_ms = self._invoke_system_one(
            operation="choose_relaxation",
            failure_label="조건 완화 분류",
            state=state,
            questions={
                "relaxation_action": action_question,
                "relaxation_mode": mode_question,
            },
        )

        try:
            action_obj = response.choices["relaxation_action"]
            mode_obj = response.choices["relaxation_mode"]
            selected_action = action_obj.choice
            selected_mode = mode_obj.choice
            action_diag = _extract_choice_diagnostics("relaxation_action", action_obj)
            mode_diag = _extract_choice_diagnostics("relaxation_mode", mode_obj)
        except (AttributeError, KeyError, TypeError) as exc:
            raise self._classification_error(
                message=f"Jev가 예상치 못한 조건 완화 응답 구조를 반환했습니다: {exc}",
                operation="choose_relaxation",
                state=state,
                duration_ms=duration_ms,
                exc=exc,
            ) from exc

        choices = {
            "relaxation_action": action_diag,
            "relaxation_mode": mode_diag,
        }
        allowed_actions = {action.value: action for action in available_actions}
        if selected_action not in allowed_actions:
            raise self._classification_error(
                message=(
                    f"Jev가 허용된 완화 작업 목록({sorted(allowed_actions)})에 없는 "
                    f"작업 {selected_action!r}를 반환했습니다."
                ),
                operation="choose_relaxation",
                state=state,
                duration_ms=duration_ms,
                choices=choices,
            )

        allowed_modes = {mode.value: mode for mode in RelaxationMode}
        if selected_mode not in allowed_modes:
            raise self._classification_error(
                message=(
                    f"Jev가 유효한 완화 방식 목록({sorted(allowed_modes)})에 없는 "
                    f"방식 {selected_mode!r}를 반환했습니다."
                ),
                operation="choose_relaxation",
                state=state,
                duration_ms=duration_ms,
                choices=choices,
            )

        return RelaxationClassificationResult(
            decision=RelaxationDecision(
                action=allowed_actions[selected_action],
                mode=allowed_modes[selected_mode],
            ),
            diagnostics=ClassifierCallDiagnostics(
                operation="choose_relaxation",
                model=self._model,
                input_summary=state,
                choices=choices,
                duration_ms=duration_ms,
            ),
        )

    def choose_relaxation(
        self,
        *,
        available_actions: Sequence[RelaxationAction],
        criteria: SearchCriteria,
        candidate_count: int,
        last_user_text: str | None = None,
    ) -> RelaxationDecision:
        """Select the best ``RelaxationAction`` and ``RelaxationMode`` via Jev (no fallback)."""
        return self.choose_relaxation_with_diagnostics(
            available_actions=available_actions,
            criteria=criteria,
            candidate_count=candidate_count,
            last_user_text=last_user_text,
        ).decision
