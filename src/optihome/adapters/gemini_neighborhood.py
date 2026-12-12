"""Gemini adapter implementing the ``NeighborhoodAssessor`` port."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from optihome.adapters._gemini import DEFAULT_GEMINI_MODEL, GeminiClient
from optihome.adapters.neighborhood_assessor import (
    LLMNeighborhoodAssessor,
    _NeighborhoodAssessmentSchema,
)

__all__ = [
    "DEFAULT_GEMINI_MODEL",
    "GeminiNeighborhoodAssessor",
    "_NeighborhoodAssessmentSchema",
]


class GeminiNeighborhoodAssessor(LLMNeighborhoodAssessor):
    """``NeighborhoodAssessor`` backed directly by Google Gemini (``google-genai``)."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str = DEFAULT_GEMINI_MODEL,
        client_factory: Callable[[], Any] | None = None,
    ) -> None:
        super().__init__(
            backend=GeminiClient(
                api_key=api_key,
                model=model,
                client_factory=client_factory,
            )
        )
