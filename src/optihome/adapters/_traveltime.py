"""Shared TravelTime client initialization and response coercion helpers."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

from traveltime import client as default_traveltime_client
from traveltimepy.requests.transportation import (
    Cycling,
    Driving,
    PublicTransport,
    Walking,
)

from optihome.adapters import _env
from optihome.domain import TransportMode

KST = timezone(timedelta(hours=9))


class TravelTimeClientError(RuntimeError):
    """Default exception raised when TravelTime client setup or response parsing fails."""


def next_monday_morning_kst(now: datetime | None = None) -> datetime:
    """Return the next Monday at 09:00 KST for deterministic weekday commute queries."""
    base = (now or datetime.now(KST)).astimezone(KST)
    days_ahead = (7 - base.weekday()) % 7
    if days_ahead == 0:
        days_ahead = 7
    return (base + timedelta(days=days_ahead)).replace(
        hour=9,
        minute=0,
        second=0,
        microsecond=0,
    )


def transport_for_mode(
    mode: TransportMode,
    *,
    error_factory: Callable[[str], Exception] = TravelTimeClientError,
) -> Any:
    """Map domain ``TransportMode`` to its ``traveltimepy`` transportation object."""
    if mode is TransportMode.PUBLIC_TRANSPORT:
        return PublicTransport()
    if mode is TransportMode.DRIVING:
        return Driving()
    if mode is TransportMode.WALKING:
        return Walking()
    if mode is TransportMode.CYCLING:
        return Cycling()
    raise error_factory(f"지원하지 않는 이동 수단입니다: {mode}")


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
            f"TravelTime 인증 환경 변수가 설정되지 않았습니다: {exc}"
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
        raise error_factory(f"TravelTime이 예상치 못한 {label} 응답 구조를 반환했습니다.")
    if isinstance(obj, dict):
        return obj
    try:
        return dict(obj)
    except (TypeError, ValueError) as exc:
        raise error_factory(f"TravelTime이 예상치 못한 {label} 응답 구조를 반환했습니다.") from exc
