"""Port interface for open-ended constraint parsing and wizard prompt generation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Generic, Protocol, TypeVar, runtime_checkable

from optihome.domain import (
    ConstraintUpdate,
    LLMCallDiagnostics,
    QuestionTopic,
    RelaxationAction,
    RelaxationAttempt,
    RelaxationFeedback,
    SearchCriteria,
    SearchOutcome,
)

_T = TypeVar("_T")


class LLMError(RuntimeError):
    """Raised when the LLM backend fails due to configuration, transport, or parsing errors."""

    def __init__(
        self,
        message: str,
        *,
        diagnostics: LLMCallDiagnostics | None = None,
    ) -> None:
        super().__init__(message)
        self.diagnostics = diagnostics


@dataclass(frozen=True, slots=True)
class LLMCallResult(Generic[_T]):
    """Parsed LLM result paired with raw output, dropped-field, and latency diagnostics."""

    value: _T
    diagnostics: LLMCallDiagnostics


class LLMClient(Protocol):
    """Interface for parsing free-text user replies and phrasing wizard prompts."""

    def parse_constraints(
        self,
        user_text: str,
        *,
        current_criteria: SearchCriteria,
        current_topic: QuestionTopic | None,
    ) -> ConstraintUpdate:
        """Extract all mentioned structured constraint updates from ``user_text``."""
        ...

    def parse_relaxation_reply(
        self,
        user_text: str,
        *,
        current_criteria: SearchCriteria,
        pending_relaxation: RelaxationAttempt | None,
        locked_actions: frozenset[RelaxationAction],
    ) -> RelaxationFeedback:
        """Parse an open-ended reply during sparse-result relaxation (accept/revert/lock/edit)."""
        ...

    def generate_prompt(
        self,
        *,
        topic: QuestionTopic | None,
        outcome: SearchOutcome | None,
        criteria: SearchCriteria,
        candidate_count: int | None,
        last_user_text: str | None = None,
        relaxation: RelaxationAttempt | None = None,
    ) -> str:
        """Generate a focused single-step wizard prompt for the next turn."""
        ...


@runtime_checkable
class DiagnosticLLMClient(Protocol):
    """Extended ``LLMClient`` seam exposing raw output, prompt payload, and dropped fields."""

    def parse_constraints_with_diagnostics(
        self,
        user_text: str,
        *,
        current_criteria: SearchCriteria,
        current_topic: QuestionTopic | None,
    ) -> LLMCallResult[ConstraintUpdate]:
        """Extract constraint updates alongside full LLM invocation diagnostics."""
        ...

    def parse_relaxation_reply_with_diagnostics(
        self,
        user_text: str,
        *,
        current_criteria: SearchCriteria,
        pending_relaxation: RelaxationAttempt | None,
        locked_actions: frozenset[RelaxationAction],
    ) -> LLMCallResult[RelaxationFeedback]:
        """Parse a relaxation reply alongside full LLM invocation diagnostics."""
        ...

    def generate_prompt_with_diagnostics(
        self,
        *,
        topic: QuestionTopic | None,
        outcome: SearchOutcome | None,
        criteria: SearchCriteria,
        candidate_count: int | None,
        last_user_text: str | None = None,
        relaxation: RelaxationAttempt | None = None,
    ) -> LLMCallResult[str]:
        """Generate a wizard prompt alongside full LLM invocation diagnostics."""
        ...
