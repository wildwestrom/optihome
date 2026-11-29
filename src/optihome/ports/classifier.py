"""Port interface for adaptive wizard topic classification/routing."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from optihome.domain import QuestionTopic, SearchCriteria


class ClassificationError(RuntimeError):
    """Raised when the classifier backend fails; implementations must not silently fall back."""


class Classifier(Protocol):
    """Interface for selecting the next unanswered wizard topic when results are ``tooMany``."""

    def choose_next_topic(
        self,
        *,
        available_topics: Sequence[QuestionTopic],
        criteria: SearchCriteria,
        candidate_count: int,
        last_user_text: str | None = None,
    ) -> QuestionTopic:
        """Select the best next topic from ``available_topics`` to narrow the search."""
        ...
