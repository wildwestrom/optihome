"""Provider-agnostic generative backend protocol, base template, and fallback circuit breaker."""

from __future__ import annotations

import math
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any, Generic, NoReturn, Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel, ValidationError

from optihome.adapters import _env
from optihome.domain import canonical_json, serialize_domain

DEFAULT_COOLDOWN_SECONDS: float = 300.0

_SchemaT = TypeVar("_SchemaT", bound=BaseModel)
_RespT = TypeVar("_RespT", "GenerativeJsonResponse[Any]", "GenerativeTextResponse")


class GenerativeBackendFailureKind(StrEnum):
    """Classification of LLM backend failures for fallback and circuit-breaker decisions."""

    CONFIGURATION = "configuration"
    PROVIDER = "provider"
    RESPONSE = "response"


class GenerativeBackendError(RuntimeError):
    """LLM backend invocation failure preserving provider, model, latency, and raw output."""

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        model: str,
        operation: str,
        duration_ms: float,
        raw_text: str | None = None,
        prompt_payload: Any = None,
        failure_kind: GenerativeBackendFailureKind = GenerativeBackendFailureKind.PROVIDER,
        attempted_models: tuple[str, ...] = (),
        fallback_reason: str | None = None,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.model = model
        self.operation = operation
        self.duration_ms = duration_ms
        self.raw_text = raw_text
        self.prompt_payload = prompt_payload
        self.failure_kind = failure_kind
        self.attempted_models = attempted_models or (model,)
        self.fallback_reason = fallback_reason


def as_optional_int(value: Any) -> int | None:
    """Coerce a non-bool integer value to ``int``, or return ``None``."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


@dataclass(frozen=True, slots=True)
class SdkCallOutput:
    """Raw text plus optional API-reported token usage from a provider SDK call."""

    raw_text: str
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass(frozen=True, slots=True)
class GenerativeJsonResponse(Generic[_SchemaT]):
    """Validated structured JSON response paired with raw text, provider, model, and latency."""

    parsed: _SchemaT
    raw_text: str
    model: str
    duration_ms: float
    prompt_payload: Any = None
    provider: str | None = None
    attempted_models: tuple[str, ...] = ()
    fallback_reason: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass(frozen=True, slots=True)
class GenerativeTextResponse:
    """Plain-text response paired with raw text, provider, model, and latency."""

    text: str
    raw_text: str
    model: str
    duration_ms: float
    prompt_payload: Any = None
    provider: str | None = None
    attempted_models: tuple[str, ...] = ()
    fallback_reason: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


@runtime_checkable
class GenerativeBackend(Protocol):
    """Provider-agnostic seam for structured JSON and plain-text LLM generation."""

    @property
    def provider(self) -> str:
        """Return the backend provider identifier (e.g. ``gemini``, ``anthropic``)."""
        ...

    @property
    def model(self) -> str:
        """Return the configured primary model identifier for this backend."""
        ...

    def generate_json(
        self,
        *,
        schema: type[_SchemaT],
        system_instruction: str,
        payload: Mapping[str, Any],
        operation: str,
        temperature: float = 0.0,
    ) -> GenerativeJsonResponse[_SchemaT]:
        """Generate structured JSON, capture raw text before validation, and parse ``schema``."""
        ...

    def generate_text(
        self,
        *,
        system_instruction: str,
        payload: Mapping[str, Any],
        operation: str,
        temperature: float = 0.3,
    ) -> GenerativeTextResponse:
        """Generate a plain-text response with latency timing and error wrapping."""
        ...


class _BaseGenerativeBackend(ABC):
    """Shared invocation template for provider backends (timing, serialization, validation)."""

    provider: str
    _display_name: str
    _env_var_name: str
    _missing_key_message: str

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str,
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
        """Return the configured model identifier."""
        return self._model

    def _elapsed_ms(self, start: float) -> float:
        return max(0.0, (self._clock() - start) * 1000.0)

    @abstractmethod
    def _make_error(
        self,
        message: str,
        *,
        operation: str,
        duration_ms: float,
        raw_text: str | None = None,
        prompt_payload: Any = None,
        failure_kind: GenerativeBackendFailureKind = GenerativeBackendFailureKind.PROVIDER,
    ) -> GenerativeBackendError: ...

    @abstractmethod
    def _classify_exception(self, exc: BaseException) -> GenerativeBackendFailureKind: ...

    @abstractmethod
    def _create_sdk_client(self, api_key: str) -> Any: ...

    @abstractmethod
    def _call_sdk(
        self,
        client: Any,
        *,
        system_instruction: str,
        contents: str,
        temperature: float,
        response_schema: type[BaseModel] | None,
    ) -> str | SdkCallOutput: ...

    def _raise_error(
        self,
        message: str,
        *,
        operation: str,
        duration_ms: float,
        raw_text: str | None = None,
        prompt_payload: Any = None,
        failure_kind: GenerativeBackendFailureKind = GenerativeBackendFailureKind.PROVIDER,
        cause: BaseException | None = None,
    ) -> NoReturn:
        backend_error = self._make_error(
            message,
            operation=operation,
            duration_ms=duration_ms,
            raw_text=raw_text,
            prompt_payload=prompt_payload,
            failure_kind=failure_kind,
        )
        if cause is not None:
            backend_error.__cause__ = cause
        if self._error_factory is None:
            raise backend_error from cause
        raise self._error_factory(message) from backend_error

    def _get_client(self, *, operation: str, prompt_payload: Any = None) -> Any:
        if self._client_factory is not None:
            return self._client_factory()
        api_key = _env.resolve_env_value(self._env_var_name, self._explicit_api_key)
        if not api_key:
            self._raise_error(
                self._missing_key_message,
                operation=operation,
                duration_ms=0.0,
                prompt_payload=prompt_payload,
                failure_kind=GenerativeBackendFailureKind.CONFIGURATION,
            )
        return self._create_sdk_client(api_key)

    def _invoke(
        self,
        *,
        system_instruction: str,
        payload: Mapping[str, Any],
        operation: str,
        temperature: float,
        response_schema: type[BaseModel] | None = None,
    ) -> tuple[SdkCallOutput, float, Any]:
        start = self._clock()
        serialized_payload = serialize_domain(payload)
        contents = canonical_json(serialized_payload)

        try:
            client = self._get_client(operation=operation, prompt_payload=serialized_payload)
            sdk_result = self._call_sdk(
                client,
                system_instruction=system_instruction,
                contents=contents,
                temperature=temperature,
                response_schema=response_schema,
            )
        except GenerativeBackendError:
            raise
        except Exception as exc:
            if self._error_factory is not None and isinstance(
                exc.__cause__, GenerativeBackendError
            ):
                raise
            duration_ms = self._elapsed_ms(start)
            self._raise_error(
                f"{self._display_name} {operation} 요청에 실패했습니다: {exc}",
                operation=operation,
                duration_ms=duration_ms,
                prompt_payload=serialized_payload,
                failure_kind=self._classify_exception(exc),
                cause=exc,
            )

        output = (
            sdk_result
            if isinstance(sdk_result, SdkCallOutput)
            else SdkCallOutput(raw_text=sdk_result)
        )
        duration_ms = self._elapsed_ms(start)
        if not output.raw_text.strip():
            self._raise_error(
                f"{self._display_name}가 빈 {operation} 응답을 반환했습니다.",
                operation=operation,
                duration_ms=duration_ms,
                raw_text=output.raw_text,
                prompt_payload=serialized_payload,
                failure_kind=GenerativeBackendFailureKind.RESPONSE,
            )
        return output, duration_ms, serialized_payload

    def generate_json(
        self,
        *,
        schema: type[_SchemaT],
        system_instruction: str,
        payload: Mapping[str, Any],
        operation: str,
        temperature: float = 0.0,
    ) -> GenerativeJsonResponse[_SchemaT]:
        """Generate structured JSON, capture raw text before validation, and parse ``schema``."""
        output, duration_ms, serialized_payload = self._invoke(
            system_instruction=system_instruction,
            payload=payload,
            operation=operation,
            temperature=temperature,
            response_schema=schema,
        )
        try:
            parsed = schema.model_validate_json(output.raw_text)
        except ValidationError as exc:
            self._raise_error(
                f"{self._display_name}가 올바르지 않은 {operation} JSON을 반환했습니다: {exc}",
                operation=operation,
                duration_ms=duration_ms,
                raw_text=output.raw_text,
                prompt_payload=serialized_payload,
                failure_kind=GenerativeBackendFailureKind.RESPONSE,
                cause=exc,
            )
        return GenerativeJsonResponse(
            parsed=parsed,
            raw_text=output.raw_text,
            model=self._model,
            provider=self.provider,
            duration_ms=duration_ms,
            prompt_payload=serialized_payload,
            attempted_models=(self._model,),
            input_tokens=output.input_tokens,
            output_tokens=output.output_tokens,
        )

    def generate_text(
        self,
        *,
        system_instruction: str,
        payload: Mapping[str, Any],
        operation: str,
        temperature: float = 0.3,
    ) -> GenerativeTextResponse:
        """Generate a plain-text response with latency timing and error wrapping."""
        output, duration_ms, serialized_payload = self._invoke(
            system_instruction=system_instruction,
            payload=payload,
            operation=operation,
            temperature=temperature,
        )
        return GenerativeTextResponse(
            text=output.raw_text.strip(),
            raw_text=output.raw_text,
            model=self._model,
            provider=self.provider,
            duration_ms=duration_ms,
            prompt_payload=serialized_payload,
            attempted_models=(self._model,),
            input_tokens=output.input_tokens,
            output_tokens=output.output_tokens,
        )


@dataclass(frozen=True, slots=True)
class _BreakerEntry:
    benched_until: float
    reason: str

    @property
    def is_permanent(self) -> bool:
        return math.isinf(self.benched_until)


class FallbackGenerativeBackend:
    """Composite ``GenerativeBackend`` with ordered failover and per-backend circuit breaker.

    - ``CONFIGURATION`` failures (missing/invalid API key) bench a backend for this instance's
      lifetime.
    - ``PROVIDER`` failures (quota, rate limit, network, 5xx) bench a backend for
      ``cooldown_seconds`` before retrying.
    - ``RESPONSE`` failures (empty output, invalid JSON) fall back for the current call without
      tripping the circuit breaker.
    """

    def __init__(
        self,
        backends: Sequence[GenerativeBackend],
        *,
        cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not backends:
            raise ValueError("FallbackGenerativeBackend requires at least one backend.")
        if cooldown_seconds < 0:
            raise ValueError("cooldown_seconds must be non-negative.")
        self._backends: tuple[GenerativeBackend, ...] = tuple(backends)
        self._cooldown_seconds = float(cooldown_seconds)
        self._clock = clock
        self._lock = threading.Lock()
        self._benched: dict[int, _BreakerEntry] = {}

    @property
    def provider(self) -> str:
        """Return the primary backend's provider identifier."""
        return self._backends[0].provider

    @property
    def model(self) -> str:
        """Return the primary backend's model identifier."""
        return self._backends[0].model

    @property
    def backends(self) -> tuple[GenerativeBackend, ...]:
        """Return the ordered backends configured for fallback."""
        return self._backends

    def _active_bench(self, idx: int, now: float) -> _BreakerEntry | None:
        with self._lock:
            entry = self._benched.get(idx)
            if entry is None:
                return None
            if now >= entry.benched_until:
                del self._benched[idx]
                return None
            return entry

    def _record_success(self, idx: int) -> None:
        with self._lock:
            self._benched.pop(idx, None)

    def _record_failure(
        self,
        idx: int,
        err: GenerativeBackendError,
        now: float,
    ) -> None:
        if err.failure_kind is GenerativeBackendFailureKind.RESPONSE:
            return
        if err.failure_kind is GenerativeBackendFailureKind.CONFIGURATION:
            benched_until = math.inf
        else:
            if self._cooldown_seconds <= 0.0:
                return
            benched_until = now + self._cooldown_seconds
        with self._lock:
            self._benched[idx] = _BreakerEntry(
                benched_until=benched_until,
                reason=str(err),
            )

    def _select_candidates(
        self,
        now: float,
    ) -> tuple[list[tuple[int, GenerativeBackend]], list[str]]:
        available: list[tuple[int, GenerativeBackend]] = []
        temporarily_benched: list[tuple[int, GenerativeBackend]] = []
        skipped_reasons: list[str] = []
        permanent_reasons: list[str] = []

        for idx, backend in enumerate(self._backends):
            entry = self._active_bench(idx, now)
            if entry is None:
                available.append((idx, backend))
                continue
            note = f"skipped {backend.provider}({backend.model}): {entry.reason}"
            skipped_reasons.append(note)
            if entry.is_permanent:
                permanent_reasons.append(note)
            else:
                temporarily_benched.append((idx, backend))

        if available:
            return available, skipped_reasons
        # All non-permanent backends are in cooldown: retry them while keeping permanent
        # CONFIGURATION failures benched for the runtime's lifetime.
        if temporarily_benched:
            return temporarily_benched, permanent_reasons
        return [], permanent_reasons

    def _run_with_fallback(
        self,
        *,
        operation: str,
        invoke: Callable[[GenerativeBackend], _RespT],
    ) -> _RespT:
        candidates, failure_notes = self._select_candidates(self._clock())
        if not candidates:
            last_backend = self._backends[-1]
            reason = "; ".join(failure_notes)
            raise GenerativeBackendError(
                f"사용 가능한 LLM 백엔드가 없습니다: {reason}",
                provider=last_backend.provider,
                model=last_backend.model,
                operation=operation,
                duration_ms=0.0,
                failure_kind=GenerativeBackendFailureKind.CONFIGURATION,
                attempted_models=(),
                fallback_reason=reason,
            )

        attempted_models: list[str] = []
        last_error: GenerativeBackendError | None = None
        total_duration_ms = 0.0

        for idx, backend in candidates:
            try:
                response = invoke(backend)
            except GenerativeBackendError as exc:
                self._record_failure(idx, exc, self._clock())
                attempted_models.extend(exc.attempted_models or (backend.model,))
                failure_notes.append(f"{backend.provider}({backend.model}): {exc}")
                total_duration_ms += exc.duration_ms
                last_error = exc
                continue

            self._record_success(idx)
            attempted_models.extend(response.attempted_models or (response.model,))
            fallback_reason = "; ".join(failure_notes) if failure_notes else response.fallback_reason
            return replace(
                response,
                attempted_models=tuple(attempted_models),
                fallback_reason=fallback_reason,
            )

        assert last_error is not None
        combined_reason = "; ".join(failure_notes) if failure_notes else None
        raise GenerativeBackendError(
            str(last_error),
            provider=last_error.provider,
            model=last_error.model,
            operation=operation,
            duration_ms=total_duration_ms,
            raw_text=last_error.raw_text,
            prompt_payload=last_error.prompt_payload,
            failure_kind=last_error.failure_kind,
            attempted_models=tuple(attempted_models),
            fallback_reason=combined_reason,
        ) from last_error

    def generate_json(
        self,
        *,
        schema: type[_SchemaT],
        system_instruction: str,
        payload: Mapping[str, Any],
        operation: str,
        temperature: float = 0.0,
    ) -> GenerativeJsonResponse[_SchemaT]:
        """Generate structured JSON using the first healthy backend, falling back on error."""
        return self._run_with_fallback(
            operation=operation,
            invoke=lambda backend: backend.generate_json(
                schema=schema,
                system_instruction=system_instruction,
                payload=payload,
                operation=operation,
                temperature=temperature,
            ),
        )

    def generate_text(
        self,
        *,
        system_instruction: str,
        payload: Mapping[str, Any],
        operation: str,
        temperature: float = 0.3,
    ) -> GenerativeTextResponse:
        """Generate plain text using the first healthy backend, falling back on error."""
        return self._run_with_fallback(
            operation=operation,
            invoke=lambda backend: backend.generate_text(
                system_instruction=system_instruction,
                payload=payload,
                operation=operation,
                temperature=temperature,
            ),
        )
