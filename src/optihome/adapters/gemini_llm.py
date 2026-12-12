"""Gemini adapter implementing the ``LLMClient`` port."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from optihome.adapters._gemini import DEFAULT_GEMINI_MODEL, GeminiClient
from optihome.adapters.llm_client import (
    StructuredLLMClient,
    _CommuteSchema,
    _ConstraintUpdateSchema,
    _RelaxationFeedbackSchema,
)

__all__ = [
    "DEFAULT_GEMINI_MODEL",
    "GeminiLLMClient",
    "_CommuteSchema",
    "_ConstraintUpdateSchema",
    "_RelaxationFeedbackSchema",
]


class GeminiLLMClient(StructuredLLMClient):
    """``LLMClient`` backed directly by Google Gemini (``google-genai``)."""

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
