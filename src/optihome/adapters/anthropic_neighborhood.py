"""Anthropic Claude adapter implementing the ``NeighborhoodAssessor`` port."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from optihome.adapters._anthropic import DEFAULT_ANTHROPIC_MODEL, AnthropicClient
from optihome.adapters.neighborhood_assessor import LLMNeighborhoodAssessor

__all__ = [
    "DEFAULT_ANTHROPIC_MODEL",
    "AnthropicNeighborhoodAssessor",
]


class AnthropicNeighborhoodAssessor(LLMNeighborhoodAssessor):
    """``NeighborhoodAssessor`` backed directly by Anthropic Claude (``anthropic``)."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str = DEFAULT_ANTHROPIC_MODEL,
        client_factory: Callable[[], Any] | None = None,
    ) -> None:
        super().__init__(
            backend=AnthropicClient(
                api_key=api_key,
                model=model,
                client_factory=client_factory,
            )
        )
