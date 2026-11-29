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
    QuestionTopic.COMMUTE: "Primary required commute destination and maximum travel time.",
    QuestionTopic.BUDGET: "Maximum spending caps (sale price, deposit, or monthly rent).",
    QuestionTopic.DEAL: "Preferred deal structure (sale / 매매, jeonse / 전세, or wolse / 월세).",
    QuestionTopic.HOUSING_TYPE: (
        "Preferred building type (apartment, villa, detached house, or officetel)."
    ),
    QuestionTopic.FLOOR_SPACE: "Minimum exclusive floor space in square meters (or pyeong).",
    QuestionTopic.EXTRA_COMMUTE: (
        "Any additional required or preferred commute destinations "
        "(e.g., partner's workplace, school, gym, or transit hub)."
    ),
}

_RELAXATION_ACTION_DESCRIPTIONS: dict[RelaxationAction, str] = {
    RelaxationAction.EXPAND_COMMUTE: (
        "Increase the allowed commute travel time for required commute constraints."
    ),
    RelaxationAction.INCREASE_BUDGET: (
        "Raise the maximum budget cap for the active deal type."
    ),
    RelaxationAction.BROADEN_HOUSING_TYPES: (
        "Include additional housing types beyond the current building-type filter."
    ),
    RelaxationAction.BROADEN_DEALS: (
        "Include additional deal types (sale, jeonse, wolse) beyond the current filter."
    ),
    RelaxationAction.LOWER_MIN_FLOOR_SPACE: (
        "Lower the minimum exclusive floor space requirement."
    ),
}

_RELAXATION_MODE_DESCRIPTIONS: dict[RelaxationMode, str] = {
    RelaxationMode.PROPOSE: (
        "Ask the user to confirm before changing their constraints "
        "(prefer for sensitive changes like budget or deal structure)."
    ),
    RelaxationMode.AUTO_APPLY: (
        "Relax constraints automatically in the background for quick, low-friction adjustments "
        "(prefer for small commute-time or minor filter expansions)."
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
            raise ClassificationError("Missing TypeSafe API key (TYPESAFE_API_KEY).")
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
                message=f"Jev {failure_label} failed: {exc}",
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
                "Too many housing candidates remain. Which unanswered constraint topic "
                "will most effectively and naturally narrow the user's search next?"
            ),
            criteria=criteria_map,
        )

        response, duration_ms = self._invoke_system_one(
            operation="choose_next_topic",
            failure_label="topic classification",
            state=state,
            questions={"next_topic": question},
        )

        try:
            choice_obj = response.choices["next_topic"]
            selected_value = choice_obj.choice
            choice_diag = _extract_choice_diagnostics("next_topic", choice_obj)
        except (AttributeError, KeyError, TypeError) as exc:
            raise self._classification_error(
                message=f"Jev returned unexpected response structure: {exc}",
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
                    f"Jev returned topic {selected_value!r} outside available topics "
                    f"{sorted(allowed_by_value)}."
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
                "Too few housing candidates remain. Which single constraint should be loosened "
                "first to surface more realistic options with minimal friction?"
            ),
            criteria=action_criteria,
        )
        mode_question = Choice(
            instructions=(
                "Should this constraint relaxation be proposed for confirmation ('propose') "
                "or auto-applied in the background ('auto_apply')?"
            ),
            criteria=mode_criteria,
        )

        response, duration_ms = self._invoke_system_one(
            operation="choose_relaxation",
            failure_label="relaxation classification",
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
                message=f"Jev returned unexpected relaxation response structure: {exc}",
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
                    f"Jev returned relaxation action {selected_action!r} outside available actions "
                    f"{sorted(allowed_actions)}."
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
                    f"Jev returned relaxation mode {selected_mode!r} outside valid modes "
                    f"{sorted(allowed_modes)}."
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
