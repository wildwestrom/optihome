"""TypeSafe SDK (Jev) adapter implementing the ``Classifier`` port with no fallback."""

from __future__ import annotations

import os
from collections.abc import Callable, Sequence
from typing import Any

from dotenv import load_dotenv
from typesafe_sdk import Choice, TypeSafeClient

from optihome.domain import QuestionTopic, SearchCriteria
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
