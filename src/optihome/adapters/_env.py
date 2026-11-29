"""Centralized lazy ``.env`` loading for external service adapters."""

from __future__ import annotations

import os

from dotenv import load_dotenv


def load_adapter_env() -> None:
    """Lazily load ``.env`` variables into ``os.environ`` without overriding existing values."""
    load_dotenv()


def resolve_env_values(*items: tuple[str, str | None]) -> tuple[str, ...]:
    """Resolve ``(var_name, explicit_value)`` pairs, loading ``.env`` at most once if needed."""
    if any(explicit is None for _, explicit in items):
        load_adapter_env()
    return tuple(
        explicit if explicit is not None else os.environ.get(var_name, "")
        for var_name, explicit in items
    )


def resolve_env_value(var_name: str, explicit_value: str | None = None) -> str:
    """Return ``explicit_value`` if provided, else lazily load ``.env`` and read ``var_name``."""
    (value,) = resolve_env_values((var_name, explicit_value))
    return value
