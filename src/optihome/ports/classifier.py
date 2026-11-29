"""Port interface for adaptive wizard topic classification/routing."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from optihome.domain import (
    QuestionTopic,
    RelaxationAction,
    RelaxationDecision,
    SearchCriteria,
)


class ClassificationError(RuntimeError):
    """Raised when the classifier backend fails; implementations must not silently fall back."""


class Classifier(Protocol):
    """Interface for adaptive wizard routing (``tooMany`` topics and ``tooFew`` relaxations)."""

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

    def choose_relaxation(
        self,
        *,
        available_actions: Sequence[RelaxationAction],
        criteria: SearchCriteria,
        candidate_count: int,
        last_user_text: str | None = None,
    ) -> RelaxationDecision:
        """Select the best ``RelaxationAction`` and ``RelaxationMode`` when results are ``tooFew``."""
        ...
