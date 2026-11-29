"""TypeSafe SDK (Jev) adapter implementing the ``Classifier`` port with no fallback."""

from __future__ import annotations

import os
from collections.abc import Callable, Sequence
from typing import Any

from dotenv import load_dotenv
from typesafe_sdk import Choice, TypeSafeClient

from optihome.domain import (
    QuestionTopic,
    RelaxationAction,
    RelaxationDecision,
    RelaxationMode,
    SearchCriteria,
)
from optihome.ports import ClassificationError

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
    return {
        "candidate_count": candidate_count,
        "last_user_text": last_user_text or "",
        "active_constraints": {
            "commute_count": len(criteria.commute_constraints),
            "commutes": [
                f"{c.label} ({c.priority.value}, {c.max_travel_minutes}m)"
                for c in criteria.commute_constraints
            ],
            "budget_max_sale": criteria.budget.max_sale,
            "budget_max_deposit": criteria.budget.max_deposit,
            "budget_max_monthly_rent": criteria.budget.max_monthly_rent,
            "deals": [d.value for d in criteria.deals] if criteria.deals is not None else None,
            "housing_types": [h.value for h in criteria.housing_types]
            if criteria.housing_types is not None
            else None,
            "min_floor_space": criteria.min_floor_space,
        },
    }


class JevClassifier:
    """``Classifier`` backed by TypeSafe SDK's Jev model (no heuristic fallback)."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str = DEFAULT_JEV_MODEL,
        client_factory: Callable[[], Any] | None = None,
    ) -> None:
        if api_key is None and client_factory is None:
            load_dotenv()
        self._api_key = api_key if api_key is not None else os.environ.get("TYPESAFE_API_KEY", "")
        self._model = model
        self._client_factory = client_factory

    def _get_client(self) -> Any:
        if self._client_factory is not None:
            return self._client_factory()
        if not self._api_key:
            raise ClassificationError("Missing TypeSafe API key (TYPESAFE_API_KEY).")
        return TypeSafeClient(api_key=self._api_key, model=self._model)

    def choose_next_topic(
        self,
        *,
        available_topics: Sequence[QuestionTopic],
        criteria: SearchCriteria,
        candidate_count: int,
        last_user_text: str | None = None,
    ) -> QuestionTopic:
        """Select the best next unanswered topic from ``available_topics`` via Jev."""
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

        try:
            with self._get_client() as client:
                response = client.system_one(
                    state=state,
                    questions={"next_topic": question},
                    model=self._model,
                )
        except ClassificationError:
            raise
        except Exception as exc:
            raise ClassificationError(f"Jev topic classification failed: {exc}") from exc

        try:
            selected_value = response.choices["next_topic"].choice
        except (AttributeError, KeyError, TypeError) as exc:
            raise ClassificationError(
                f"Jev returned unexpected response structure: {exc}"
            ) from exc

        allowed_by_value = {topic.value: topic for topic in available_topics}
        if selected_value not in allowed_by_value:
            raise ClassificationError(
                f"Jev returned topic {selected_value!r} outside available topics "
                f"{sorted(allowed_by_value)}."
            )
        return allowed_by_value[selected_value]

    def choose_relaxation(
        self,
        *,
        available_actions: Sequence[RelaxationAction],
        criteria: SearchCriteria,
        candidate_count: int,
        last_user_text: str | None = None,
    ) -> RelaxationDecision:
        """Select the best ``RelaxationAction`` and ``RelaxationMode`` via Jev (no fallback)."""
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

        try:
            with self._get_client() as client:
                response = client.system_one(
                    state=state,
                    questions={
                        "relaxation_action": action_question,
                        "relaxation_mode": mode_question,
                    },
                    model=self._model,
                )
        except ClassificationError:
            raise
        except Exception as exc:
            raise ClassificationError(f"Jev relaxation classification failed: {exc}") from exc

        try:
            selected_action = response.choices["relaxation_action"].choice
            selected_mode = response.choices["relaxation_mode"].choice
        except (AttributeError, KeyError, TypeError) as exc:
            raise ClassificationError(
                f"Jev returned unexpected relaxation response structure: {exc}"
            ) from exc

        allowed_actions = {action.value: action for action in available_actions}
        if selected_action not in allowed_actions:
            raise ClassificationError(
                f"Jev returned relaxation action {selected_action!r} outside available actions "
                f"{sorted(allowed_actions)}."
            )

        allowed_modes = {mode.value: mode for mode in RelaxationMode}
        if selected_mode not in allowed_modes:
            raise ClassificationError(
                f"Jev returned relaxation mode {selected_mode!r} outside valid modes "
                f"{sorted(allowed_modes)}."
            )

        return RelaxationDecision(
            action=allowed_actions[selected_action],
            mode=allowed_modes[selected_mode],
        )
