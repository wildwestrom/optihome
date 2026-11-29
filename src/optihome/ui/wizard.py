"""Starter wizard form capturing single-POI commute, budget, and housing filters."""

from __future__ import annotations

import streamlit as st

from optihome.domain import (
    Budget,
    Deal,
    HousingType,
    SearchCriteria,
    TransportMode,
)

_HOUSING_LABELS: dict[HousingType, str] = {
    HousingType.APARTMENT: "Apartment (아파트)",
    HousingType.VILLA: "Villa (연립다세대)",
    HousingType.DETACHED: "Detached (단독다가구)",
    HousingType.OFFICETEL: "Officetel (오피스텔)",
}

_DEAL_LABELS: dict[Deal, str] = {
    Deal.SALE: "Sale (매매)",
    Deal.JEONSE: "Jeonse (전세)",
    Deal.WOLSE: "Wolse (월세)",
}

_TRANSPORT_LABELS: dict[TransportMode, str] = {
    TransportMode.PUBLIC_TRANSPORT: "Public Transport",
    TransportMode.DRIVING: "Driving",
    TransportMode.WALKING: "Walking",
    TransportMode.CYCLING: "Cycling",
}


def _optional_positive_int(value: int) -> int | None:
    return value if value > 0 else None


def render_starter_wizard() -> SearchCriteria | None:
    """Render the starter search form in the sidebar and return ``SearchCriteria`` on submit."""
    with st.sidebar:
        st.header("Commute & Budget Search")
        with st.form("single_poi_search_form"):
            destination = st.text_input(
                "Destination address",
                placeholder="e.g. 서울특별시 강남구 테헤란로 152",
                help="Enter a road or jibun address geocodable by Naver Maps.",
            )
            max_travel_minutes = st.slider(
                "Max commute time (minutes)",
                min_value=5,
                max_value=90,
                value=30,
                step=5,
            )
            transport_mode = st.selectbox(
                "Transport mode",
                options=list(TransportMode),
                format_func=lambda m: _TRANSPORT_LABELS[m],
            )

            st.subheader("Budget caps (만원, 0 = no limit)")
            max_sale = st.number_input(
                "Max sale price (매매)",
                min_value=0,
                value=0,
                step=5_000,
            )
            max_deposit = st.number_input(
                "Max deposit (전세 / 월세 보증금)",
                min_value=0,
                value=30_000,
                step=5_000,
            )
            max_monthly_rent = st.number_input(
                "Max monthly rent (월세)",
                min_value=0,
                value=100,
                step=10,
            )

            st.subheader("Optional housing filters")
            selected_housing = st.multiselect(
                "Housing types (leave blank for all)",
                options=list(HousingType),
                format_func=lambda ht: _HOUSING_LABELS[ht],
            )
            selected_deals = st.multiselect(
                "Deal types (leave blank for all)",
                options=list(Deal),
                format_func=lambda d: _DEAL_LABELS[d],
            )
            use_min_floor_space = st.checkbox("Set minimum floor space (m²)", value=False)
            min_floor_space_val = st.number_input(
                "Min floor space (m²)",
                min_value=0.0,
                value=33.0,
                step=5.0,
                disabled=not use_min_floor_space,
            )

            submitted = st.form_submit_button("Search", type="primary", use_container_width=True)

    if not submitted:
        return None

    return SearchCriteria(
        destination_query=destination.strip(),
        max_travel_minutes=int(max_travel_minutes),
        budget=Budget(
            max_sale=_optional_positive_int(int(max_sale)),
            max_deposit=_optional_positive_int(int(max_deposit)),
            max_monthly_rent=_optional_positive_int(int(max_monthly_rent)),
        ),
        housing_types=tuple(selected_housing) if selected_housing else None,
        deals=tuple(selected_deals) if selected_deals else None,
        min_floor_space=float(min_floor_space_val) if use_min_floor_space else None,
        transport_mode=transport_mode or TransportMode.PUBLIC_TRANSPORT,
    )
