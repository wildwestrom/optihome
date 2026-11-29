"""Minimal Streamlit shell entrypoint for OptiHome."""

from __future__ import annotations

import streamlit as st
from housing import HousingDB  # noqa: F401
from traveltime import client as traveltime_client  # noqa: F401

from optihome.ui.map import render_map


def run() -> None:
    """Render the minimal OptiHome Streamlit shell with an empty interactive map."""
    st.set_page_config(page_title="OptiHome", layout="wide")
    st.title("OptiHome")
    render_map()


if __name__ == "__main__":
    run()
