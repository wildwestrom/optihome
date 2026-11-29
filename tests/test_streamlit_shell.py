"""Tests for the OptiHome Streamlit shell (optihome.app.main)."""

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
    assert len(at.sidebar.text_input) >= 2


def test_streamlit_shell_renders_search_result_for_all_outcomes() -> None:
    from optihome.domain import (
        Candidate,
        CommuteConstraint,
        Deal,
        GeocodedLocation,
        HousingType,
        Precision,
        Priority,
        ResolvedCommuteConstraint,
        SearchOutcome,
        SearchResult,
    )

    iso = {
        "type": "Polygon",
        "coordinates": [
            [[127.0, 37.49], [127.06, 37.49], [127.06, 37.52], [127.0, 37.52], [127.0, 37.49]]
        ],
    }
    resolved = (
        ResolvedCommuteConstraint(
            constraint=CommuteConstraint(
                label="Work",
                destination_query="테헤란로 152",
                max_travel_minutes=30,
                priority=Priority.REQUIRED,
            ),
            destination=GeocodedLocation(
                query="테헤란로 152",
                lat=37.5000263,
                lon=127.0365456,
                road_address="서울특별시 강남구 테헤란로 152",
            ),
            isochrone_geojson=iso,
        ),
    )

    for outcome, count, intersection in (
        (SearchOutcome.TOO_FEW, 0, None),
        (SearchOutcome.TOO_FEW, 1, iso),
        (SearchOutcome.TARGET_REACHED, 4, iso),
        (SearchOutcome.TOO_MANY, 12, iso),
    ):
        cands = [
            Candidate(
                location_id=i,
                housing_type=HousingType.APARTMENT,
                deal=Deal.JEONSE,
                precision=Precision.JIBUN,
                transaction_count=1,
                lat=37.50 + i * 0.001,
                lon=127.03,
                address=f"서울특별시 강남구 역삼동 {i}",
                latest_amount_manwon=30_000,
                latest_contract_date="2026-10-15",
            )
            for i in range(1, count + 1)
        ]
        result = SearchResult(
            resolved_constraints=resolved,
            required_intersection_geojson=intersection,
            candidates=cands,
            outcome=outcome,
            total_matching_transactions=count,
        )
        at = AppTest.from_file(str(APP_PATH))
        at.session_state["last_search_result"] = result
        at.run(timeout=15)

        assert not at.exception
        assert any(m.label == "Candidates" and m.value == f"{count:,}" for m in at.metric)
