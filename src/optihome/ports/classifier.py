"""Port interface for adaptive wizard topic classification/routing."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from optihome.domain import (
    ClassifierCallDiagnostics,
    QuestionTopic,
    RelaxationAction,
    RelaxationDecision,
    SearchCriteria,
)


class ClassificationError(RuntimeError):
    """Raised when the classifier backend fails; implementations must not silently fall back."""

    def __init__(
        self,
        message: str,
        *,
        diagnostics: ClassifierCallDiagnostics | None = None,
    ) -> None:
        super().__init__(message)
        self.diagnostics = diagnostics


@dataclass(frozen=True, slots=True)
class TopicClassificationResult:
    """Selected ``QuestionTopic`` paired with per-label confidence and probabilities."""

    topic: QuestionTopic
    diagnostics: ClassifierCallDiagnostics


@dataclass(frozen=True, slots=True)
class RelaxationClassificationResult:
    """Selected ``RelaxationDecision`` paired with per-label confidence and probabilities."""

    decision: RelaxationDecision
    diagnostics: ClassifierCallDiagnostics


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


@runtime_checkable
class DiagnosticClassifier(Protocol):
    """Extended ``Classifier`` seam exposing per-label confidence and probability maps."""

    def choose_next_topic_with_diagnostics(
        self,
        *,
        available_topics: Sequence[QuestionTopic],
        criteria: SearchCriteria,
        candidate_count: int,
        last_user_text: str | None = None,
    ) -> TopicClassificationResult:
        """Select the best next topic alongside full classification diagnostics."""
        ...

    def choose_relaxation_with_diagnostics(
        self,
        *,
        available_actions: Sequence[RelaxationAction],
        criteria: SearchCriteria,
        candidate_count: int,
        last_user_text: str | None = None,
    ) -> RelaxationClassificationResult:
        """Select the best relaxation decision alongside full classification diagnostics."""
        ...
