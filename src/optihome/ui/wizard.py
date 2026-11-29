"""Starter wizard form capturing multi-POI commute constraints, budget, and housing filters."""

from __future__ import annotations

import streamlit as st

from optihome.domain import (
    Budget,
    CommuteConstraint,
    Deal,
    HousingType,
    Priority,
    SearchCriteria,
    TransportMode,
)

MAX_COMMUTE_CONSTRAINTS: int = 5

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

_PRIORITY_LABELS: dict[Priority, str] = {
    Priority.REQUIRED: "Required (must be reachable)",
    Priority.PREFERRED: "Preferred (ranking only)",
}


def _optional_positive_int(value: int) -> int | None:
    return value if value > 0 else None


def render_starter_wizard() -> SearchCriteria | None:
    """Render the multi-POI search form in the sidebar and return ``SearchCriteria`` on submit."""
    with st.sidebar:
        st.header("Commute & Budget Search")

        count = int(st.session_state.setdefault("commute_constraint_count", 1))
        add_col, remove_col = st.columns(2)
        if add_col.button(
            "+ Add destination",
            disabled=count >= MAX_COMMUTE_CONSTRAINTS,
            use_container_width=True,
        ):
            st.session_state["commute_constraint_count"] = min(count + 1, MAX_COMMUTE_CONSTRAINTS)
            count = int(st.session_state["commute_constraint_count"])
        if remove_col.button(
            "- Remove last",
            disabled=count <= 1,
            use_container_width=True,
        ):
            st.session_state["commute_constraint_count"] = max(count - 1, 1)
            count = int(st.session_state["commute_constraint_count"])

        with st.form("multi_poi_search_form"):
            draft_constraints: list[CommuteConstraint] = []
            for idx in range(count):
                st.subheader(f"Commute #{idx + 1}")
                default_label = "Work" if idx == 0 else f"Destination {idx + 1}"
                label = st.text_input(
                    "Label",
                    value=default_label,
                    key=f"commute_label_{idx}",
                )
                destination = st.text_input(
                    "Destination address",
                    placeholder="e.g. 서울특별시 강남구 테헤란로 152",
                    help="Enter a road or jibun address geocodable by Naver Maps.",
                    key=f"commute_dest_{idx}",
                )
                priority = st.selectbox(
                    "Priority",
                    options=list(Priority),
                    index=0 if idx == 0 else 1,
                    format_func=lambda p: _PRIORITY_LABELS[p],
                    key=f"commute_priority_{idx}",
                )
                max_travel_minutes = st.slider(
                    "Max commute time (minutes)",
                    min_value=5,
                    max_value=90,
                    value=30,
                    step=5,
                    key=f"commute_minutes_{idx}",
                )
                transport_mode = st.selectbox(
                    "Transport mode",
                    options=list(TransportMode),
                    format_func=lambda m: _TRANSPORT_LABELS[m],
                    key=f"commute_mode_{idx}",
                )
                query = destination.strip()
                draft_constraints.append(
                    CommuteConstraint(
                        label=label.strip() or query,
                        destination_query=query,
                        max_travel_minutes=int(max_travel_minutes),
                        priority=priority or Priority.REQUIRED,
                        transport_mode=transport_mode or TransportMode.PUBLIC_TRANSPORT,
                    )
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

    constraints = [c for c in draft_constraints if c.destination_query]

    return SearchCriteria(
        commute_constraints=tuple(constraints),
        budget=Budget(
            max_sale=_optional_positive_int(int(max_sale)),
            max_deposit=_optional_positive_int(int(max_deposit)),
            max_monthly_rent=_optional_positive_int(int(max_monthly_rent)),
        ),
        housing_types=tuple(selected_housing) if selected_housing else None,
        deals=tuple(selected_deals) if selected_deals else None,
        min_floor_space=float(min_floor_space_val) if use_min_floor_space else None,
    )
