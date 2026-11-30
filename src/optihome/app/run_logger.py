"""Thread-safe JSONL-only run logger and sinks for OptiHome lifecycle traces."""

from __future__ import annotations

import json
import math
import os
import re
import threading
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, TextIO, TypeVar

from optihome.domain import ErrorDiagnostics, canonical_json, serialize_domain

_T = TypeVar("_T")

DEFAULT_LOG_DIR = Path("logs")
LOG_DIR_ENV_VAR = "OPTIHOME_LOG_DIR"
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_DOT_RUN_RE = re.compile(r"\.{2,}")


def resolve_log_dir(log_dir: str | Path | None = None) -> Path:
    """Resolve the JSONL log directory from ``log_dir``, ``OPTIHOME_LOG_DIR``, or ``logs/``."""
    if log_dir is not None:
        return Path(log_dir)
    env_dir = os.environ.get(LOG_DIR_ENV_VAR, "").strip()
    return Path(env_dir) if env_dir else DEFAULT_LOG_DIR


def _sanitize_run_id_for_filename(run_id: str) -> str:
    cleaned = _SAFE_FILENAME_RE.sub("_", run_id.strip())
    cleaned = _DOT_RUN_RE.sub("_", cleaned).strip(".")
    return cleaned or "run"


def _default_utc_now() -> datetime:
    return datetime.now(UTC)


def _normalize_duration_ms(duration_ms: float | None) -> float | None:
    if duration_ms is None:
        return None
    if isinstance(duration_ms, bool) or not isinstance(duration_ms, (int, float)):
        raise TypeError(f"duration_ms must be numeric or None, got {type(duration_ms).__name__}")
    val = float(duration_ms)
    if not math.isfinite(val):
        raise ValueError(f"Cannot serialize non-finite float value: {duration_ms!r}")
    rounded = round(max(0.0, val), 3)
    return 0.0 if rounded == 0.0 else rounded


class RunLogSink(Protocol):
    """Sink seam for emitting serialized JSONL run-trace lines."""

    strict: bool

    def write_line(self, *, run_id: str, timestamp: datetime, line: str) -> None:
        """Persist one single-line JSONL record for ``run_id``."""
        ...

    def file_for_run(self, run_id: str) -> Path | None:
        """Return the backing file path for ``run_id``, if file-backed."""
        ...

    def close_run(self, run_id: str) -> None:
        """Flush and release any open resources associated with ``run_id``."""
        ...

    def close(self) -> None:
        """Flush and release any open sink resources."""
        ...


class InMemoryRunLogSink:
    """Strict thread-safe in-memory JSONL sink for headless and unit tests."""

    def __init__(self, *, strict: bool = True) -> None:
        self.strict = strict
        self._lock = threading.Lock()
        self._lines: list[str] = []
        self._records: list[dict[str, Any]] = []

    def write_line(self, *, run_id: str, timestamp: datetime, line: str) -> None:
        """Validate JSON line syntax and store the line and parsed record."""
        _ = run_id, timestamp
        parsed = json.loads(line)
        if not isinstance(parsed, dict):
            raise TypeError(f"JSONL line must decode to a JSON object, got {type(parsed).__name__}")
        with self._lock:
            self._lines.append(line)
            self._records.append(parsed)

    def file_for_run(self, run_id: str) -> Path | None:
        """Return ``None`` because the in-memory sink has no backing files."""
        _ = run_id
        return None

    def lines(self, *, run_id: str | None = None) -> tuple[str, ...]:
        """Return emitted JSONL lines, optionally filtered to a single ``run_id``."""
        with self._lock:
            if run_id is None:
                return tuple(self._lines)
            return tuple(
                line
                for line, rec in zip(self._lines, self._records, strict=True)
                if rec.get("run_id") == run_id
            )

    def records(self, *, run_id: str | None = None) -> tuple[dict[str, Any], ...]:
        """Return decoded JSONL envelope dicts, optionally filtered to ``run_id``."""
        with self._lock:
            if run_id is None:
                return tuple(self._records)
            return tuple(rec for rec in self._records if rec.get("run_id") == run_id)

    def run_ids(self) -> tuple[str, ...]:
        """Return distinct ``run_id`` values in order of first appearance."""
        seen: list[str] = []
        seen_set: set[str] = set()
        with self._lock:
            for rec in self._records:
                rid = rec.get("run_id")
                if isinstance(rid, str) and rid not in seen_set:
                    seen_set.add(rid)
                    seen.append(rid)
        return tuple(seen)

    def clear(self) -> None:
        """Remove all recorded lines and decoded records."""
        with self._lock:
            self._lines.clear()
            self._records.clear()

    def close_run(self, run_id: str) -> None:
        """No-op per-run close hook matching ``RunLogSink``."""
        _ = run_id

    def close(self) -> None:
        """No-op close hook matching ``RunLogSink``."""


class JsonlFileSink:
    """Thread-safe JSONL file sink writing one flushed file per ``run_id``."""

    def __init__(
        self,
        *,
        log_dir: str | Path | None = None,
        strict: bool = False,
    ) -> None:
        self._explicit_log_dir = Path(log_dir) if log_dir is not None else None
        self.strict = strict
        self._lock = threading.Lock()
        self._paths: dict[str, Path] = {}
        self._handles: dict[str, TextIO] = {}
        self._closed_runs: set[str] = set()
        self._closed = False

    @property
    def log_dir(self) -> Path:
        """Return the resolved target directory for JSONL run files."""
        return resolve_log_dir(self._explicit_log_dir)

    def write_line(self, *, run_id: str, timestamp: datetime, line: str) -> None:
        """Append one JSONL line to the ``run_id`` file under a lock and flush immediately."""
        with self._lock:
            if self._closed:
                if self.strict:
                    raise RuntimeError("JsonlFileSink is closed.")
                return
            if run_id in self._closed_runs:
                if self.strict:
                    raise RuntimeError(f"JsonlFileSink run {run_id!r} is closed.")
                return
            self._write_line_locked(run_id=run_id, timestamp=timestamp, line=line)

    def _write_line_locked(self, *, run_id: str, timestamp: datetime, line: str) -> None:
        handle = self._handles.get(run_id)
        if handle is None:
            path = self._paths.get(run_id)
            if path is None:
                target_dir = self.log_dir
                target_dir.mkdir(parents=True, exist_ok=True)
                ts_prefix = timestamp.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
                safe_id = _sanitize_run_id_for_filename(run_id)
                path = target_dir / f"{ts_prefix}_{safe_id}.jsonl"
            handle = path.open("a", encoding="utf-8")
            self._paths[run_id] = path
            self._handles[run_id] = handle
        handle.write(line + "\n")
        handle.flush()

    def file_for_run(self, run_id: str) -> Path | None:
        """Return the ``Path`` created for ``run_id``, or ``None`` if not yet opened."""
        with self._lock:
            return self._paths.get(run_id)

    def close_run(self, run_id: str) -> None:
        """Flush and close the open file handle for ``run_id``, if any."""
        with self._lock:
            self._closed_runs.add(run_id)
            handle = self._handles.pop(run_id, None)
        if handle is not None:
            try:
                handle.close()
            except OSError:
                if self.strict:
                    raise

    def close(self) -> None:
        """Flush and close all open JSONL file handles idempotently."""
        with self._lock:
            self._closed = True
            handles = list(self._handles.values())
            self._handles.clear()
        for handle in handles:
            try:
                handle.close()
            except OSError:
                if self.strict:
                    raise


class RunLogger:
    """Thread-safe JSONL lifecycle and pipeline trace logger."""

    def __init__(
        self,
        *,
        sink: RunLogSink | None = None,
        log_dir: str | Path | None = None,
        now_fn: Callable[[], datetime] = _default_utc_now,
    ) -> None:
        if sink is not None and log_dir is not None:
            raise ValueError("Pass either 'sink' or 'log_dir' to RunLogger, not both.")
        self._sink: RunLogSink = sink if sink is not None else JsonlFileSink(log_dir=log_dir)
        self._now_fn = now_fn
        self._emit_lock = threading.Lock()

    @property
    def sink(self) -> RunLogSink:
        """Return the underlying ``RunLogSink``."""
        return self._sink

    def _run_best_effort(self, fn: Callable[[], _T], default: _T) -> _T:
        if self._sink.strict:
            return fn()
        try:
            return fn()
        except Exception:  # noqa: BLE001 - best-effort logging must never crash live sessions
            return default

    def log(
        self,
        *,
        run_id: str,
        step: int | None,
        event: str,
        payload: Mapping[str, Any] | None = None,
        duration_ms: float | None = None,
        cancel_event: threading.Event | None = None,
    ) -> str | None:
        """Serialize and emit one uniform JSONL envelope record."""
        return self._run_best_effort(
            lambda: self._emit(
                run_id=run_id,
                step=step,
                event=event,
                payload=payload,
                duration_ms=duration_ms,
                cancel_event=cancel_event,
            ),
            None,
        )

    def _emit(
        self,
        *,
        run_id: str,
        step: int | None,
        event: str,
        payload: Mapping[str, Any] | None,
        duration_ms: float | None,
        cancel_event: threading.Event | None = None,
    ) -> str | None:
        if not isinstance(run_id, str) or not run_id.strip():
            raise ValueError("run_id must be a non-empty string.")
        if not isinstance(event, str) or not event.strip():
            raise ValueError("event must be a non-empty string.")
        if step is not None and (isinstance(step, bool) or not isinstance(step, int)):
            raise TypeError(f"step must be an int or None, got {type(step).__name__}")
        if payload is not None and not isinstance(payload, Mapping):
            raise TypeError(f"payload must be a Mapping or None, got {type(payload).__name__}")

        encoded_payload = serialize_domain(dict(payload)) if payload is not None else {}
        normalized_duration = _normalize_duration_ms(duration_ms)
        with self._emit_lock:
            if cancel_event is not None and cancel_event.is_set():
                return None
            now = self._now_fn().astimezone(UTC)
            envelope = {
                "ts": now.isoformat(),
                "run_id": run_id,
                "step": step,
                "event": str(event),
                "duration_ms": normalized_duration,
                "payload": encoded_payload,
            }
            line = canonical_json(envelope)
            self._sink.write_line(run_id=run_id, timestamp=now, line=line)
        return line

    def log_diagnostic(
        self,
        *,
        run_id: str,
        step: int | None,
        event: str,
        diagnostics: Any,
        duration_ms: float | None = None,
        cancel_event: threading.Event | None = None,
    ) -> str | None:
        """Serialize a domain diagnostic object and emit one uniform JSONL trace record."""
        return self._run_best_effort(
            lambda: self._emit_diagnostic(
                run_id=run_id,
                step=step,
                event=event,
                diagnostics=diagnostics,
                duration_ms=duration_ms,
                cancel_event=cancel_event,
            ),
            None,
        )

    def _emit_diagnostic(
        self,
        *,
        run_id: str,
        step: int | None,
        event: str,
        diagnostics: Any,
        duration_ms: float | None,
        cancel_event: threading.Event | None = None,
    ) -> str | None:
        serialized = serialize_domain(diagnostics)
        if not isinstance(serialized, Mapping):
            raise TypeError(
                f"Diagnostic payload must serialize to a Mapping, got {type(serialized).__name__}"
            )
        resolved_duration = (
            duration_ms
            if duration_ms is not None
            else getattr(diagnostics, "duration_ms", None)
        )
        return self._emit(
            run_id=run_id,
            step=step,
            event=event,
            payload=serialized,
            duration_ms=resolved_duration,
            cancel_event=cancel_event,
        )

    def log_error(
        self,
        *,
        run_id: str,
        step: int | None,
        error: ErrorDiagnostics,
        operation: str | None = None,
        handled: bool | None = None,
        extra: Mapping[str, Any] | None = None,
        duration_ms: float | None = None,
    ) -> str | None:
        """Emit an ``error`` event preserving full exception type, message, and traceback."""
        return self._run_best_effort(
            lambda: self._emit(
                run_id=run_id,
                step=step,
                event="error",
                payload=self._build_error_payload(
                    error=error,
                    operation=operation,
                    handled=handled,
                    extra=extra,
                ),
                duration_ms=duration_ms,
            ),
            None,
        )

    @staticmethod
    def _build_error_payload(
        *,
        error: ErrorDiagnostics,
        operation: str | None,
        handled: bool | None,
        extra: Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = serialize_domain(error)
        if operation is not None:
            payload["operation"] = operation
        if handled is not None:
            payload["handled"] = bool(handled)
        if extra is not None:
            for key, value in extra.items():
                payload[str(key)] = value
        return payload

    def file_for_run(self, run_id: str) -> Path | None:
        """Return the backing file path for ``run_id`` when using a file sink."""
        return self._sink.file_for_run(run_id)

    def close_run(self, run_id: str) -> None:
        """Close the open file handle for a finished or reset ``run_id`` safely."""
        self._run_best_effort(lambda: self._sink.close_run(run_id), None)

    def close(self) -> None:
        """Close the underlying sink safely."""
        self._run_best_effort(self._sink.close, None)
