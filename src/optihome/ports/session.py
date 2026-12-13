"""Port interface for persisting and loading serialized wizard session snapshots."""

from __future__ import annotations

from typing import Protocol, runtime_checkable


class SessionStoreError(RuntimeError):
    """Raised when the underlying session store fails to read or write a session."""


@runtime_checkable
class SessionStore(Protocol):
    """Durable key-value store for serialized wizard session JSON payloads."""

    def load(self, session_id: str) -> str | None:
        """Return the stored JSON payload for ``session_id``, or ``None`` if absent."""
        ...

    def save(self, session_id: str, payload_json: str) -> None:
        """Insert or replace the stored JSON payload for ``session_id``."""
        ...

    def delete(self, session_id: str) -> None:
        """Delete any stored session entry for ``session_id`` (no-op if absent)."""
        ...
