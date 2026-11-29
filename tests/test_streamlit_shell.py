"""Tests for the minimal OptiHome Streamlit shell (optihome.app.main)."""

from __future__ import annotations

from pathlib import Path

from housing import HousingDB
from streamlit.testing.v1 import AppTest
from traveltime import client as traveltime_client

APP_PATH = Path(__file__).resolve().parents[1] / "src" / "optihome" / "app" / "main.py"


def test_workspace_exposes_data_layer_clients() -> None:
    assert HousingDB is not None
    assert callable(traveltime_client)


def test_streamlit_shell_boots_without_exceptions() -> None:
    at = AppTest.from_file(str(APP_PATH))
    at.run(timeout=15)

    assert not at.exception
    assert len(at.title) == 1
    assert "OptiHome" in at.title[0].value
