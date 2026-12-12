"""Shared Anthropic Claude invocation, structured JSON validation, timing, and error wrapping."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import anthropic
from pydantic import BaseModel

from optihome.adapters._llm_backend import (
    GenerativeBackendError,
    GenerativeBackendFailureKind,
    SdkCallOutput,
    _BaseGenerativeBackend,
    as_optional_int,
)

DEFAULT_ANTHROPIC_MODEL: str = "claude-haiku-5-5"
DEFAULT_ANTHROPIC_MAX_TOKENS: int = 2048


class AnthropicError(GenerativeBackendError):
    """Anthropic Claude invocation failure preserving model, operation, latency, and raw output."""

    def __init__(
        self,
        message: str,
        *,
        model: str,
        operation: str,
        duration_ms: float,
        raw_text: str | None = None,
        prompt_payload: Any = None,
        failure_kind: GenerativeBackendFailureKind = GenerativeBackendFailureKind.PROVIDER,
    ) -> None:
        super().__init__(
            message,
            provider="anthropic",
            model=model,
            operation=operation,
            duration_ms=duration_ms,
            raw_text=raw_text,
            prompt_payload=prompt_payload,
            failure_kind=failure_kind,
        )


def _extract_response_text(response: Any) -> str:
    content = getattr(response, "content", None)
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        block_type = getattr(block, "type", None)
        text = getattr(block, "text", None)
        if block_type == "text" and isinstance(text, str):
            parts.append(text)
    return "".join(parts)


class AnthropicClient(_BaseGenerativeBackend):
    """Shared Anthropic Claude backend handling setup, timing, raw text capture, and validation."""

    provider: str = "anthropic"
    _display_name: str = "Claude"
    _env_var_name: str = "ANTHROPIC_API_KEY"
    _missing_key_message: str = "Anthropic API 키(ANTHROPIC_API_KEY)가 설정되지 않았습니다."

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str = DEFAULT_ANTHROPIC_MODEL,
        max_tokens: int = DEFAULT_ANTHROPIC_MAX_TOKENS,
        client_factory: Callable[[], Any] | None = None,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        super().__init__(
            api_key=api_key,
            model=model,
            client_factory=client_factory,
            clock=clock,
        )
        self._max_tokens = max_tokens

    def _make_error(
        self,
        message: str,
        *,
        operation: str,
        duration_ms: float,
        raw_text: str | None = None,
        prompt_payload: Any = None,
        failure_kind: GenerativeBackendFailureKind = GenerativeBackendFailureKind.PROVIDER,
    ) -> AnthropicError:
        return AnthropicError(
            message,
            model=self._model,
            operation=operation,
            duration_ms=duration_ms,
            raw_text=raw_text,
            prompt_payload=prompt_payload,
            failure_kind=failure_kind,
        )

    def _classify_exception(self, exc: BaseException) -> GenerativeBackendFailureKind:
        if isinstance(
            exc,
            (
                anthropic.AuthenticationError,
                anthropic.PermissionDeniedError,
                anthropic.CredentialsError,
            ),
        ):
            return GenerativeBackendFailureKind.CONFIGURATION
        return GenerativeBackendFailureKind.PROVIDER

    def _create_sdk_client(self, api_key: str) -> Any:
        return anthropic.Anthropic(api_key=api_key)

    def _call_sdk(
        self,
        client: Any,
        *,
        system_instruction: str,
        contents: str,
        temperature: float,
        response_schema: type[BaseModel] | None,
    ) -> SdkCallOutput:
        del temperature  # Anthropic SDK 2.x Messages.create omits temperature
        kwargs: dict[str, Any] = {
            "model": self._model,
            "max_tokens": self._max_tokens,
            "system": system_instruction,
            "messages": [{"role": "user", "content": contents}],
        }
        if response_schema is not None:
            kwargs["output_config"] = {
                "format": {
                    "type": "json_schema",
                    "schema": anthropic.transform_schema(response_schema),
                }
            }
        response = client.messages.create(**kwargs)
        usage = getattr(response, "usage", None)
        input_tokens = as_optional_int(getattr(usage, "input_tokens", None))
        output_tokens = as_optional_int(getattr(usage, "output_tokens", None))
        return SdkCallOutput(
            raw_text=_extract_response_text(response),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
