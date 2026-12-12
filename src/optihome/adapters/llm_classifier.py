"""Provider-agnostic structured-output LLM adapter implementing ``DiagnosticClassifier``."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Literal

from pydantic import BaseModel, create_model

from optihome.adapters._classifier_prompts import (
    NEXT_TOPIC_INSTRUCTIONS,
    RELAXATION_ACTION_DESCRIPTIONS,
    RELAXATION_ACTION_INSTRUCTIONS,
    RELAXATION_MODE_DESCRIPTIONS,
    RELAXATION_MODE_INSTRUCTIONS,
    TOPIC_DESCRIPTIONS,
    summarize_classifier_state,
)
from optihome.adapters._llm_backend import GenerativeBackend, GenerativeBackendError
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

_TOPIC_SYSTEM_INSTRUCTION: str = (
    f"{NEXT_TOPIC_INSTRUCTIONS}\n"
    "입력 JSON의 available_topics 키 중 정확히 하나만 선택해 JSON 스키마에 맞춰 반환하세요."
)

_RELAXATION_SYSTEM_INSTRUCTION: str = (
    f"{RELAXATION_ACTION_INSTRUCTIONS}\n"
    f"{RELAXATION_MODE_INSTRUCTIONS}\n"
    "입력 JSON의 available_actions 및 available_modes 키 중 각각 정확히 하나씩 선택해 "
    "JSON 스키마에 맞춰 반환하세요."
)


def _topic_schema_for(available_topics: Sequence[QuestionTopic]) -> type[BaseModel]:
    allowed_values = tuple(topic.value for topic in available_topics)
    topic_literal = Literal[allowed_values]  # type: ignore[valid-type]
    return create_model("_DynamicTopicChoiceSchema", next_topic=(topic_literal, ...))


def _relaxation_schema_for(available_actions: Sequence[RelaxationAction]) -> type[BaseModel]:
    allowed_actions = tuple(action.value for action in available_actions)
    action_literal = Literal[allowed_actions]  # type: ignore[valid-type]
    return create_model(
        "_DynamicRelaxationChoiceSchema",
        relaxation_action=(action_literal, ...),
        relaxation_mode=(RelaxationMode, ...),
    )


class LLMClassifier:
    """``DiagnosticClassifier`` backed by any structured-output ``GenerativeBackend``."""

    def __init__(
        self,
        *,
        backend: GenerativeBackend,
        temperature: float = 0.0,
    ) -> None:
        self._backend = backend
        self._temperature = float(temperature)

    @property
    def model(self) -> str:
        """Return the underlying generative model identifier."""
        return self._backend.model

    @property
    def provider(self) -> str:
        """Return the underlying generative provider identifier."""
        return self._backend.provider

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
            model=self._backend.model,
            input_summary=state,
            choices=choices if choices is not None else {},
            duration_ms=duration_ms,
            error=ErrorDiagnostics.from_exception(err_obj),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
        return ClassificationError(message, diagnostics=diag)

    def choose_next_topic_with_diagnostics(
        self,
        *,
        available_topics: Sequence[QuestionTopic],
        criteria: SearchCriteria,
        candidate_count: int,
        last_user_text: str | None = None,
    ) -> TopicClassificationResult:
        """Select the best next topic via structured LLM JSON output."""
        if not available_topics:
            raise ValueError("available_topics must be non-empty.")

        state = summarize_classifier_state(criteria, candidate_count, last_user_text)
        payload: dict[str, Any] = {
            "state": state,
            "available_topics": {
                topic.value: TOPIC_DESCRIPTIONS[topic] for topic in available_topics
            },
        }
        try:
            response = self._backend.generate_json(
                schema=_topic_schema_for(available_topics),
                system_instruction=_TOPIC_SYSTEM_INSTRUCTION,
                payload=payload,
                operation="choose_next_topic",
                temperature=self._temperature,
            )
        except GenerativeBackendError as exc:
            raise self._classification_error(
                message=str(exc),
                operation="choose_next_topic",
                state=state,
                duration_ms=exc.duration_ms,
                exc=exc,
            ) from exc

        selected_value = str(getattr(response.parsed, "next_topic", ""))
        choice_diag = ClassificationChoiceDiagnostics(
            question="next_topic",
            choice=selected_value,
            confidence=None,
            probabilities={},
        )
        choices = {"next_topic": choice_diag}
        allowed = {topic.value: topic for topic in available_topics}
        if selected_value not in allowed:
            raise self._classification_error(
                message=(
                    f"{self._backend.model}가 허용된 주제 목록({sorted(allowed)})에 없는 "
                    f"주제 {selected_value!r}를 반환했습니다."
                ),
                operation="choose_next_topic",
                state=state,
                duration_ms=response.duration_ms,
                choices=choices,
                input_tokens=response.input_tokens,
                output_tokens=response.output_tokens,
            )

        return TopicClassificationResult(
            topic=allowed[selected_value],
            diagnostics=ClassifierCallDiagnostics(
                operation="choose_next_topic",
                model=response.model,
                input_summary=state,
                choices=choices,
                duration_ms=response.duration_ms,
                input_tokens=response.input_tokens,
                output_tokens=response.output_tokens,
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
        """Select the best next unanswered topic via structured LLM JSON output."""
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
        """Select the best ``RelaxationAction`` and ``RelaxationMode`` via structured LLM JSON."""
        if not available_actions:
            raise ValueError("available_actions must be non-empty.")

        state = summarize_classifier_state(criteria, candidate_count, last_user_text)
        payload: dict[str, Any] = {
            "state": state,
            "available_actions": {
                action.value: RELAXATION_ACTION_DESCRIPTIONS[action]
                for action in available_actions
            },
            "available_modes": {
                mode.value: RELAXATION_MODE_DESCRIPTIONS[mode] for mode in RelaxationMode
            },
        }
        try:
            response = self._backend.generate_json(
                schema=_relaxation_schema_for(available_actions),
                system_instruction=_RELAXATION_SYSTEM_INSTRUCTION,
                payload=payload,
                operation="choose_relaxation",
                temperature=self._temperature,
            )
        except GenerativeBackendError as exc:
            raise self._classification_error(
                message=str(exc),
                operation="choose_relaxation",
                state=state,
                duration_ms=exc.duration_ms,
                exc=exc,
            ) from exc

        selected_action_value = str(getattr(response.parsed, "relaxation_action", ""))
        selected_mode_raw = getattr(response.parsed, "relaxation_mode", None)
        selected_mode = (
            selected_mode_raw
            if isinstance(selected_mode_raw, RelaxationMode)
            else RelaxationMode(str(selected_mode_raw))
        )
        choices = {
            "relaxation_action": ClassificationChoiceDiagnostics(
                question="relaxation_action",
                choice=selected_action_value,
                confidence=None,
                probabilities={},
            ),
            "relaxation_mode": ClassificationChoiceDiagnostics(
                question="relaxation_mode",
                choice=selected_mode.value,
                confidence=None,
                probabilities={},
            ),
        }
        allowed_actions = {action.value: action for action in available_actions}
        if selected_action_value not in allowed_actions:
            raise self._classification_error(
                message=(
                    f"{self._backend.model}가 허용된 완화 작업 목록({sorted(allowed_actions)})에 없는 "
                    f"작업 {selected_action_value!r}를 반환했습니다."
                ),
                operation="choose_relaxation",
                state=state,
                duration_ms=response.duration_ms,
                choices=choices,
                input_tokens=response.input_tokens,
                output_tokens=response.output_tokens,
            )

        return RelaxationClassificationResult(
            decision=RelaxationDecision(
                action=allowed_actions[selected_action_value],
                mode=selected_mode,
            ),
            diagnostics=ClassifierCallDiagnostics(
                operation="choose_relaxation",
                model=response.model,
                input_summary=state,
                choices=choices,
                duration_ms=response.duration_ms,
                input_tokens=response.input_tokens,
                output_tokens=response.output_tokens,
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
        """Select the best ``RelaxationAction`` and ``RelaxationMode`` via structured LLM JSON."""
        return self.choose_relaxation_with_diagnostics(
            available_actions=available_actions,
            criteria=criteria,
            candidate_count=candidate_count,
            last_user_text=last_user_text,
        ).decision
