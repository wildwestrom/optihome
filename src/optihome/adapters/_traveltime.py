"""Shared TravelTime client initialization and response coercion helpers."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from traveltime import client as default_traveltime_client

from optihome.adapters import _env


class TravelTimeClientError(RuntimeError):
    """Default exception raised when TravelTime client setup or response parsing fails."""


def get_traveltime_client(
    *,
    client_factory: Callable[[], Any] | None = None,
    error_factory: Callable[[str], Exception] = TravelTimeClientError,
    client_builder: Callable[[], Any] = default_traveltime_client,
) -> Any:
    """Return a TravelTime client via ``client_factory`` or lazy env credentials."""
    if client_factory is not None:
        return client_factory()
    _env.load_adapter_env()
    try:
        return client_builder()
    except KeyError as exc:
        raise error_factory(
            f"Missing TravelTime credential environment variable: {exc}"
        ) from exc


def response_to_dict(
    obj: Any,
    *,
    label: str,
    error_factory: Callable[[str], Exception] = TravelTimeClientError,
) -> dict[str, Any]:
    """Coerce a TravelTime Pydantic model, mapping, or pair iterable into a ``dict``."""
    if hasattr(obj, "model_dump"):
        dumped = obj.model_dump()
        if isinstance(dumped, dict):
            return dumped
        raise error_factory(f"TravelTime returned unexpected {label} structure.")
    if isinstance(obj, dict):
        return obj
    try:
        return dict(obj)
    except (TypeError, ValueError) as exc:
        raise error_factory(f"TravelTime returned unexpected {label} structure.") from exc
