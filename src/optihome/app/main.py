"""Streamlit entrypoint for OptiHome."""

from __future__ import annotations

import streamlit as st

from optihome.adapters import (
    CachedGeocoder,
    CachedIsochroneProvider,
    HousingDBRepository,
    NaverGeocoder,
    SqliteApiCache,
    TravelTimeIsochroneProvider,
)
from optihome.app.search import DestinationNotFoundError, SinglePoiSearchService
from optihome.domain import MAX_CANDIDATES, MIN_CANDIDATES, SearchOutcome, SearchResult
from optihome.ports import GeocodingError, IsochroneError
from optihome.ui.map import render_map
from optihome.ui.wizard import render_starter_wizard

_OUTCOME_LABELS: dict[SearchOutcome, str] = {
    SearchOutcome.TOO_FEW: f"Too few candidates (< {MIN_CANDIDATES})",
    SearchOutcome.TARGET_REACHED: f"Target reached ({MIN_CANDIDATES}–{MAX_CANDIDATES} candidates)",
    SearchOutcome.TOO_MANY: f"Too many candidates (> {MAX_CANDIDATES})",
}


@st.cache_resource
def get_search_service() -> SinglePoiSearchService:
    """Construct and cache the default single-POI search service."""
    api_cache = SqliteApiCache()
    return SinglePoiSearchService(
        geocoder=CachedGeocoder(inner=NaverGeocoder(), cache=api_cache),
        isochrone_provider=CachedIsochroneProvider(
            inner=TravelTimeIsochroneProvider(),
            cache=api_cache,
        ),
        housing_repo=HousingDBRepository(),
    )


def _render_result_summary(result: SearchResult) -> None:
    col1, col2, col3 = st.columns(3)
    col1.metric("Candidates", f"{len(result.candidates):,}")
    col2.metric("Matching transactions", f"{result.total_matching_transactions:,}")
    col3.metric("Search outcome", _OUTCOME_LABELS[result.outcome])
    st.caption(f"Destination: {result.destination.display_address}")


def run() -> None:
    """Render the OptiHome Streamlit workspace with starter search wizard and map."""
    st.set_page_config(page_title="OptiHome", layout="wide")
    st.title("OptiHome")

    criteria = render_starter_wizard()
    if criteria is not None:
        if not criteria.destination_query:
            st.warning("Please enter a destination address before searching.")
        else:
            with st.spinner("Searching within commute isochrone..."):
                try:
                    result = get_search_service().search(criteria)
                except DestinationNotFoundError:
                    st.error(
                        f"Could not find coordinates for '{criteria.destination_query}'. "
                        "Try a more specific road or jibun address."
                    )
                except (GeocodingError, IsochroneError, FileNotFoundError) as exc:
                    st.error(f"Search failed: {exc}")
                else:
                    st.session_state["last_search_result"] = result

    last_result: SearchResult | None = st.session_state.get("last_search_result")
    if last_result is not None:
        _render_result_summary(last_result)
        render_map(
            isochrone_geojson=last_result.isochrone_geojson,
            destination=last_result.destination,
            candidates=last_result.candidates,
        )
    else:
        render_map()


if __name__ == "__main__":
    run()
