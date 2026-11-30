"""Shared pytest configuration isolating runtime JSONL logs from the repository."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolate_optihome_log_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPTIHOME_LOG_DIR", str(tmp_path / "optihome_logs"))
