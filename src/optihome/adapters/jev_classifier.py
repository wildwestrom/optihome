"""System One (TypeSafe SDK) adapters for Jev and Liquid AI decision models."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Literal

from typesafe_sdk import Choice, TypeSafeClient

from optihome.adapters import _env
from optihome.adapters._classifier_prompts import (
    NEXT_TOPIC_INSTRUCTIONS,
    RELAXATION_ACTION_DESCRIPTIONS,
    RELAXATION_ACTION_INSTRUCTIONS,
    RELAXATION_MODE_DESCRIPTIONS,
    RELAXATION_MODE_INSTRUCTIONS,
    TOPIC_DESCRIPTIONS,
    as_finite_float,
    as_optional_int,
    summarize_classifier_state,
)
from optihome.domain import (
    ClassificationChoiceDiagnostics,
    ClassifierCallDiagnostics,
    ErrorDiagnostics,
    QuestionTopic,
    RelaxationAction,
    RelaxationDecision,
    RelaxationMode,
    SearchCriteria,
)
from optihome.ports import (
    ClassificationError,
    RelaxationClassificationResult,
    TopicClassificationResult,
)

DEFAULT_JEV_MODEL: str = "jev-latest"
DEFAULT_LIQUID_MODEL: str = "d1.3-ultra"
DEFAULT_LIQUID_BASE_URL: str = "https://api.liquid.ai/decisions"


def _extract_choice_diagnostics(
    question_name: str,
    choice_obj: Any,
) -> ClassificationChoiceDiagnostics:
    selected_value = str(choice_obj.choice)
    confidence = as_finite_float(getattr(choice_obj, "confidence", None))
    raw_probs = getattr(choice_obj, "probabilities", None)
    probabilities: dict[str, float] = {}
    if isinstance(raw_probs, Mapping):
        for key, val in raw_probs.items():
            parsed_prob = as_finite_float(val)
            if parsed_prob is not None:
                probabilities[str(key)] = parsed_prob
    return ClassificationChoiceDiagnostics(
        question=question_name,
        choice=selected_value,
        confidence=confidence,
        probabilities=probabilities,
    )


def _extract_usage_tokens(response: Any) -> tuple[int | None, int | None]:
    usage = getattr(response, "usage", None)
    if usage is None:
        return None, None
    input_tokens = as_optional_int(getattr(usage, "input_tokens", None))
    output_tokens = as_optional_int(getattr(usage, "output_tokens", None))
    return input_tokens, output_tokens


class SystemOneClassifier:
    """``DiagnosticClassifier`` backed by any TypeSafe System One API-compatible decision model."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        env_var_name: str = "TYPESAFE_API_KEY",
        missing_key_message: str = "TypeSafe API 키(TYPESAFE_API_KEY)가 설정되지 않았습니다.",
        provider_label: str = "Jev",
        model: str = DEFAULT_JEV_MODEL,
        base_url: str | None = None,
        compression: Literal["zstd", False] | None = None,
        client_factory: Callable[[], Any] | None = None,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._explicit_api_key = api_key
        self._env_var_name = env_var_name
        self._missing_key_message = missing_key_message
        self._provider_label = provider_label
        self._model = model
        self._base_url = base_url
        self._compression = compression
        self._client_factory = client_factory
        self._clock = clock

    @property
    def model(self) -> str:
        """Return the configured System One model identifier."""
        return self._model

    @property
    def base_url(self) -> str | None:
        """Return the configured System One API base URL (``None`` for TypeSafe default)."""
        return self._base_url

    def _get_client(self) -> Any:
        if self._client_factory is not None:
            return self._client_factory()
        api_key = _env.resolve_env_value(self._env_var_name, self._explicit_api_key)
        if not api_key:
            raise ClassificationError(self._missing_key_message)
        return TypeSafeClient(
            api_key=api_key,
            model=self._model,
            base_url=self._base_url,
            compression=self._compression,
        )

    def _classification_error(
        self,
        *,
        message: str,
        operation: str,
        state: dict[str, Any],
        duration_ms: float,
        exc: BaseException | None = None,
        choices: dict[str, ClassificationChoiceDiagnostics] | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
    ) -> ClassificationError:
        err_obj = exc if exc is not None else ClassificationError(message)
        diag = ClassifierCallDiagnostics(
            operation=operation,
            model=self._model,
            input_summary=state,
            choices=choices if choices is not None else {},
            duration_ms=duration_ms,
            error=ErrorDiagnostics.from_exception(err_obj),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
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
                message=f"{self._provider_label} {failure_label} 요청에 실패했습니다: {exc}",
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
            topic.value: TOPIC_DESCRIPTIONS[topic] for topic in available_topics
        }
        state = summarize_classifier_state(criteria, candidate_count, last_user_text)
        question = Choice(
            instructions=NEXT_TOPIC_INSTRUCTIONS,
            criteria=criteria_map,
        )

        response, duration_ms = self._invoke_system_one(
            operation="choose_next_topic",
            failure_label="주제 분류",
            state=state,
            questions={"next_topic": question},
        )
        input_tokens, output_tokens = _extract_usage_tokens(response)

        try:
            choice_obj = response.choices["next_topic"]
            selected_value = choice_obj.choice
            choice_diag = _extract_choice_diagnostics("next_topic", choice_obj)
        except (AttributeError, KeyError, TypeError) as exc:
            raise self._classification_error(
                message=f"{self._provider_label}가 예상치 못한 응답 구조를 반환했습니다: {exc}",
                operation="choose_next_topic",
                state=state,
                duration_ms=duration_ms,
                exc=exc,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            ) from exc

        choices = {"next_topic": choice_diag}
        allowed_by_value = {topic.value: topic for topic in available_topics}
        if selected_value not in allowed_by_value:
            raise self._classification_error(
                message=(
                    f"{self._provider_label}가 허용된 주제 목록({sorted(allowed_by_value)})에 없는 "
                    f"주제 {selected_value!r}를 반환했습니다."
                ),
                operation="choose_next_topic",
                state=state,
                duration_ms=duration_ms,
                choices=choices,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            )
        return TopicClassificationResult(
            topic=allowed_by_value[selected_value],
            diagnostics=ClassifierCallDiagnostics(
                operation="choose_next_topic",
                model=self._model,
                input_summary=state,
                choices=choices,
                duration_ms=duration_ms,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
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
        """Select the best next unanswered topic from ``available_topics``."""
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
            action.value: RELAXATION_ACTION_DESCRIPTIONS[action] for action in available_actions
        }
        mode_criteria: dict[str, str] = {
            mode.value: RELAXATION_MODE_DESCRIPTIONS[mode] for mode in RelaxationMode
        }
        state = summarize_classifier_state(criteria, candidate_count, last_user_text)

        action_question = Choice(
            instructions=RELAXATION_ACTION_INSTRUCTIONS,
            criteria=action_criteria,
        )
        mode_question = Choice(
            instructions=RELAXATION_MODE_INSTRUCTIONS,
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
        input_tokens, output_tokens = _extract_usage_tokens(response)

        try:
            action_obj = response.choices["relaxation_action"]
            mode_obj = response.choices["relaxation_mode"]
            selected_action = action_obj.choice
            selected_mode = mode_obj.choice
            action_diag = _extract_choice_diagnostics("relaxation_action", action_obj)
            mode_diag = _extract_choice_diagnostics("relaxation_mode", mode_obj)
        except (AttributeError, KeyError, TypeError) as exc:
            raise self._classification_error(
                message=(
                    f"{self._provider_label}가 예상치 못한 조건 완화 응답 구조를 반환했습니다: {exc}"
                ),
                operation="choose_relaxation",
                state=state,
                duration_ms=duration_ms,
                exc=exc,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            ) from exc

        choices = {
            "relaxation_action": action_diag,
            "relaxation_mode": mode_diag,
        }
        allowed_actions = {action.value: action for action in available_actions}
        if selected_action not in allowed_actions:
            raise self._classification_error(
                message=(
                    f"{self._provider_label}가 허용된 완화 작업 목록({sorted(allowed_actions)})에 없는 "
                    f"작업 {selected_action!r}를 반환했습니다."
                ),
                operation="choose_relaxation",
                state=state,
                duration_ms=duration_ms,
                choices=choices,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            )

        allowed_modes = {mode.value: mode for mode in RelaxationMode}
        if selected_mode not in allowed_modes:
            raise self._classification_error(
                message=(
                    f"{self._provider_label}가 유효한 완화 방식 목록({sorted(allowed_modes)})에 없는 "
                    f"방식 {selected_mode!r}를 반환했습니다."
                ),
                operation="choose_relaxation",
                state=state,
                duration_ms=duration_ms,
                choices=choices,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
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
                input_tokens=input_tokens,
                output_tokens=output_tokens,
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
        """Select the best ``RelaxationAction`` and ``RelaxationMode``."""
        return self.choose_relaxation_with_diagnostics(
            available_actions=available_actions,
            criteria=criteria,
            candidate_count=candidate_count,
            last_user_text=last_user_text,
        ).decision


class JevClassifier(SystemOneClassifier):
    """``DiagnosticClassifier`` backed by TypeSafe AI's Jev model (no heuristic fallback)."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str = DEFAULT_JEV_MODEL,
        client_factory: Callable[[], Any] | None = None,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        super().__init__(
            api_key=api_key,
            env_var_name="TYPESAFE_API_KEY",
            missing_key_message="TypeSafe API 키(TYPESAFE_API_KEY)가 설정되지 않았습니다.",
            provider_label="Jev",
            model=model,
            base_url=None,
            client_factory=client_factory,
            clock=clock,
        )


class LiquidClassifier(SystemOneClassifier):
    """``DiagnosticClassifier`` backed by Liquid AI's decision models (e.g. ``d1.3-ultra``)."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str = DEFAULT_LIQUID_MODEL,
        base_url: str = DEFAULT_LIQUID_BASE_URL,
        client_factory: Callable[[], Any] | None = None,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        super().__init__(
            api_key=api_key,
            env_var_name="LIQUID_API_KEY",
            missing_key_message="Liquid API 키(LIQUID_API_KEY)가 설정되지 않았습니다.",
            provider_label="Liquid",
            model=model,
            base_url=base_url,
            compression=False,
            client_factory=client_factory,
            clock=clock,
        )
