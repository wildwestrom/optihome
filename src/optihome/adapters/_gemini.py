"""Shared Gemini invocation, structured JSON validation, timing, and error wrapping."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Generic, NoReturn, TypeVar

from google import genai
from google.genai import types as genai_types
from pydantic import BaseModel, ValidationError

from optihome.adapters import _env
from optihome.domain import canonical_json, serialize_domain

DEFAULT_GEMINI_MODEL: str = "gemini-4-hydrogen"

_SchemaT = TypeVar("_SchemaT", bound=BaseModel)


class GeminiError(RuntimeError):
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
    ) -> None:
        super().__init__(message)
        self.model = model
        self.operation = operation
        self.duration_ms = duration_ms
        self.raw_text = raw_text
        self.prompt_payload = prompt_payload


@dataclass(frozen=True, slots=True)
class GeminiJsonResponse(Generic[_SchemaT]):
    """Validated structured Gemini response paired with raw text, model, and latency."""

    parsed: _SchemaT
    raw_text: str
    model: str
    duration_ms: float
    prompt_payload: Any = None


@dataclass(frozen=True, slots=True)
class GeminiTextResponse:
    """Plain-text Gemini response paired with raw text, model, and latency."""

    text: str
    raw_text: str
    model: str
    duration_ms: float
    prompt_payload: Any = None


class GeminiClient:
    """Single shared Gemini client handling setup, timing, raw text capture, validation, and errors."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str = DEFAULT_GEMINI_MODEL,
        client_factory: Callable[[], Any] | None = None,
        error_factory: Callable[[str], Exception] | None = None,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._explicit_api_key = api_key
        self._model = model
        self._client_factory = client_factory
        self._error_factory = error_factory
        self._clock = clock

    @property
    def model(self) -> str:
        """Return the configured Gemini model identifier."""
        return self._model

    def _elapsed_ms(self, start: float) -> float:
        return max(0.0, (self._clock() - start) * 1000.0)

    def _make_gemini_error(
        self,
        message: str,
        *,
        operation: str,
        duration_ms: float,
        raw_text: str | None = None,
        prompt_payload: Any = None,
        cause: BaseException | None = None,
    ) -> GeminiError:
        gemini_error = GeminiError(
            message,
            model=self._model,
            operation=operation,
            duration_ms=duration_ms,
            raw_text=raw_text,
            prompt_payload=prompt_payload,
        )
        if cause is not None:
            gemini_error.__cause__ = cause
        return gemini_error

    def _raise_error(
        self,
        message: str,
        *,
        operation: str,
        duration_ms: float,
        raw_text: str | None = None,
        prompt_payload: Any = None,
        cause: BaseException | None = None,
    ) -> NoReturn:
        gemini_error = self._make_gemini_error(
            message,
            operation=operation,
            duration_ms=duration_ms,
            raw_text=raw_text,
            prompt_payload=prompt_payload,
            cause=cause,
        )
        if self._error_factory is None:
            raise gemini_error from cause
        raise self._error_factory(message) from gemini_error

    def _get_client(self, *, operation: str, prompt_payload: Any = None) -> Any:
        if self._client_factory is not None:
            return self._client_factory()
        api_key = _env.resolve_env_value("GEMINI_API_KEY", self._explicit_api_key)
        if not api_key:
            self._raise_error(
                "Missing Gemini API key (GEMINI_API_KEY).",
                operation=operation,
                duration_ms=0.0,
                prompt_payload=prompt_payload,
            )
        return genai.Client(api_key=api_key)

    def _invoke(
        self,
        *,
        system_instruction: str,
        payload: Mapping[str, Any],
        operation: str,
        temperature: float,
        response_schema: type[BaseModel] | None = None,
    ) -> tuple[str, float, Any]:
        start = self._clock()
        serialized_payload = serialize_domain(payload)
        client = self._get_client(operation=operation, prompt_payload=serialized_payload)
        contents = canonical_json(serialized_payload)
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

        try:
            response = client.models.generate_content(
                model=self._model,
                contents=contents,
                config=config,
            )
            raw_value = getattr(response, "text", None)
        except Exception as exc:  # noqa: BLE001 - always re-raises wrapped domain error
            duration_ms = self._elapsed_ms(start)
            self._raise_error(
                f"Gemini {operation} failed: {exc}",
                operation=operation,
                duration_ms=duration_ms,
                prompt_payload=serialized_payload,
                cause=exc,
            )

        duration_ms = self._elapsed_ms(start)
        raw_text = raw_value if isinstance(raw_value, str) else ""
        if not raw_text.strip():
            self._raise_error(
                f"Gemini returned an empty {operation} response.",
                operation=operation,
                duration_ms=duration_ms,
                raw_text=raw_text,
                prompt_payload=serialized_payload,
            )
        return raw_text, duration_ms, serialized_payload

    def generate_json(
        self,
        *,
        schema: type[_SchemaT],
        system_instruction: str,
        payload: Mapping[str, Any],
        operation: str,
        temperature: float = 0.0,
    ) -> GeminiJsonResponse[_SchemaT]:
        """Generate structured JSON, capture raw text before validation, and parse ``schema``."""
        raw_text, duration_ms, serialized_payload = self._invoke(
            system_instruction=system_instruction,
            payload=payload,
            operation=operation,
            temperature=temperature,
            response_schema=schema,
        )
        try:
            parsed = schema.model_validate_json(raw_text)
        except ValidationError as exc:
            self._raise_error(
                f"Gemini returned invalid {operation} JSON: {exc}",
                operation=operation,
                duration_ms=duration_ms,
                raw_text=raw_text,
                prompt_payload=serialized_payload,
                cause=exc,
            )
        return GeminiJsonResponse(
            parsed=parsed,
            raw_text=raw_text,
            model=self._model,
            duration_ms=duration_ms,
            prompt_payload=serialized_payload,
        )

    def generate_text(
        self,
        *,
        system_instruction: str,
        payload: Mapping[str, Any],
        operation: str,
        temperature: float = 0.3,
    ) -> GeminiTextResponse:
        """Generate a plain-text Gemini response with latency timing and error wrapping."""
        raw_text, duration_ms, serialized_payload = self._invoke(
            system_instruction=system_instruction,
            payload=payload,
            operation=operation,
            temperature=temperature,
        )
        return GeminiTextResponse(
            text=raw_text.strip(),
            raw_text=raw_text,
            model=self._model,
            duration_ms=duration_ms,
            prompt_payload=serialized_payload,
        )
