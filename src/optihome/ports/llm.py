"""Port interface for open-ended constraint parsing and wizard prompt generation."""

from __future__ import annotations

from typing import Protocol

from optihome.domain import (
    ConstraintUpdate,
    QuestionTopic,
    SearchCriteria,
    SearchOutcome,
)


class LLMError(RuntimeError):
    """Raised when the LLM backend fails due to configuration, transport, or parsing errors."""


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

    def generate_prompt(
        self,
        *,
        topic: QuestionTopic | None,
        outcome: SearchOutcome | None,
        criteria: SearchCriteria,
        candidate_count: int | None,
        last_user_text: str | None = None,
    ) -> str:
        """Generate a focused single-step wizard prompt for the next turn."""
        ...
