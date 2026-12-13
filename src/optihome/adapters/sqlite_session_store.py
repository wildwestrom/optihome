"""SQLite-backed ``SessionStore`` adapter for persisting wizard sessions across reloads."""

from __future__ import annotations

import contextlib
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from optihome.ports import SessionStoreError

DEFAULT_SESSION_DB_PATH = Path(".cache/optihome_sessions.sqlite")
SESSION_DB_PATH_ENV_VAR = "OPTIHOME_SESSION_DB_PATH"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS wizard_sessions (
    session_id TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def resolve_session_db_path(db_path: str | Path | None = None) -> Path:
    """Resolve the SQLite session DB path from ``db_path``, env var, or default."""
    if db_path is not None:
        return Path(db_path)
    env_path = os.environ.get(SESSION_DB_PATH_ENV_VAR, "").strip()
    return Path(env_path) if env_path else DEFAULT_SESSION_DB_PATH


class SqliteSessionStore:
    """Persistent SQLite ``SessionStore`` keyed by URL-safe ``session_id``."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = resolve_session_db_path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.closing(self._connect()) as con:
            con.executescript(_SCHEMA)
            con.commit()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db_path, timeout=10.0)
        con.execute("PRAGMA journal_mode=WAL;")
        return con

    def load(self, session_id: str) -> str | None:
        """Return the stored JSON payload for ``session_id``, or ``None`` if absent."""
        cleaned = session_id.strip()
        if not cleaned:
            return None
        try:
            with contextlib.closing(self._connect()) as con:
                row = con.execute(
                    "SELECT payload_json FROM wizard_sessions WHERE session_id = ?",
                    (cleaned,),
                ).fetchone()
        except sqlite3.Error as exc:
            raise SessionStoreError(f"Failed to load session '{cleaned}': {exc}") from exc
        if row is None:
            return None
        return str(row[0])

    def save(self, session_id: str, payload_json: str) -> None:
        """Insert or update the stored JSON payload for ``session_id``."""
        cleaned = session_id.strip()
        if not cleaned:
            raise ValueError("session_id must be a non-empty string.")
        now = datetime.now(UTC).isoformat()
        try:
            with contextlib.closing(self._connect()) as con:
                con.execute(
                    """
                    INSERT INTO wizard_sessions (session_id, payload_json, created_at, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(session_id)
                    DO UPDATE SET payload_json = excluded.payload_json,
                                  updated_at = excluded.updated_at
                    """,
                    (cleaned, payload_json, now, now),
                )
                con.commit()
        except sqlite3.Error as exc:
            raise SessionStoreError(f"Failed to save session '{cleaned}': {exc}") from exc

    def delete(self, session_id: str) -> None:
        """Delete any stored session entry for ``session_id`` (no-op if absent)."""
        cleaned = session_id.strip()
        if not cleaned:
            return
        try:
            with contextlib.closing(self._connect()) as con:
                con.execute(
                    "DELETE FROM wizard_sessions WHERE session_id = ?",
                    (cleaned,),
                )
                con.commit()
        except sqlite3.Error as exc:
            raise SessionStoreError(f"Failed to delete session '{cleaned}': {exc}") from exc
