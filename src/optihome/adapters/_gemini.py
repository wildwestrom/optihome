"""Shared Gemini invocation, structured JSON validation, timing, and error wrapping."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from google import genai
from google.genai import types as genai_types
from pydantic import BaseModel

from optihome.adapters._llm_backend import (
    GenerativeBackendError,
    GenerativeBackendFailureKind,
    GenerativeJsonResponse,
    GenerativeTextResponse,
    SdkCallOutput,
    _BaseGenerativeBackend,
    as_optional_int,
)

DEFAULT_GEMINI_MODEL: str = "gemini-4-hydrogen"

GeminiJsonResponse = GenerativeJsonResponse
GeminiTextResponse = GenerativeTextResponse


class GeminiError(GenerativeBackendError):
    """Gemini invocation failure preserving model, operation, latency, and raw output."""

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
            provider="gemini",
            model=model,
            operation=operation,
            duration_ms=duration_ms,
            raw_text=raw_text,
            prompt_payload=prompt_payload,
            failure_kind=failure_kind,
        )


class GeminiClient(_BaseGenerativeBackend):
    """Single shared Gemini client handling setup, timing, raw text capture, validation, and errors."""

    provider: str = "gemini"
    _display_name: str = "Gemini"
    _env_var_name: str = "GEMINI_API_KEY"
    _missing_key_message: str = "Gemini API 키(GEMINI_API_KEY)가 설정되지 않았습니다."

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str = DEFAULT_GEMINI_MODEL,
        client_factory: Callable[[], Any] | None = None,
        error_factory: Callable[[str], Exception] | None = None,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        super().__init__(
            api_key=api_key,
            model=model,
            client_factory=client_factory,
            error_factory=error_factory,
            clock=clock,
        )

    def _make_error(
        self,
        message: str,
        *,
        operation: str,
        duration_ms: float,
        raw_text: str | None = None,
        prompt_payload: Any = None,
        failure_kind: GenerativeBackendFailureKind = GenerativeBackendFailureKind.PROVIDER,
    ) -> GeminiError:
        return GeminiError(
            message,
            model=self._model,
            operation=operation,
            duration_ms=duration_ms,
            raw_text=raw_text,
            prompt_payload=prompt_payload,
            failure_kind=failure_kind,
        )

    def _classify_exception(self, exc: BaseException) -> GenerativeBackendFailureKind:
        status_code = getattr(exc, "code", None)
        if status_code in (401, 403):
            return GenerativeBackendFailureKind.CONFIGURATION
        lowered = str(exc).casefold()
        if "api_key_invalid" in lowered or "api key not valid" in lowered:
            return GenerativeBackendFailureKind.CONFIGURATION
        return GenerativeBackendFailureKind.PROVIDER

    def _create_sdk_client(self, api_key: str) -> Any:
        return genai.Client(api_key=api_key)

    def _call_sdk(
        self,
        client: Any,
        *,
        system_instruction: str,
        contents: str,
        temperature: float,
        response_schema: type[BaseModel] | None,
    ) -> SdkCallOutput:
        if response_schema is not None:
            config = genai_types.GenerateContentConfig(
                system_instruction=system_instruction,
                response_mime_type="application/json",
                response_schema=response_schema,
                temperature=temperature,
            )
        else:
            config = genai_types.GenerateContentConfig(
                system_instruction=system_instruction,
                temperature=temperature,
            )
        response = client.models.generate_content(
            model=self._model,
            contents=contents,
            config=config,
        )
        raw_value = getattr(response, "text", None)
        usage = getattr(response, "usage_metadata", None)
        input_tokens = as_optional_int(getattr(usage, "prompt_token_count", None))
        output_tokens = as_optional_int(getattr(usage, "candidates_token_count", None))
        return SdkCallOutput(
            raw_text=raw_value if isinstance(raw_value, str) else "",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
