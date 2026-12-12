"""Anthropic Claude adapter implementing the ``LLMClient`` port."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from optihome.adapters._anthropic import DEFAULT_ANTHROPIC_MODEL, AnthropicClient
from optihome.adapters.llm_client import StructuredLLMClient

__all__ = [
    "DEFAULT_ANTHROPIC_MODEL",
    "AnthropicLLMClient",
]


class AnthropicLLMClient(StructuredLLMClient):
    """``LLMClient`` backed directly by Anthropic Claude (``anthropic``)."""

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
