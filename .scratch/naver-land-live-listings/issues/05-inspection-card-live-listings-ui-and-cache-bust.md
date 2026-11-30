# 05: Live Listings Section and Single-Candidate Refresh on the Inspection Card UI

**What to build:** Add a pure-presentation **Live Listings** section to the focused `Candidate` inspection card (`src/optihome/ui/inspection.py`) and wire its user actions in `src/optihome/app/main.py`. Users can trigger an on-demand scrape for the selected candidate, immediately see criteria-matching cached listings when reopening a candidate, and explicitly bust the cache for that single candidate via a Refresh button.

**Blocked by:** 04 (Wire Live Listings Into OptiHomeRuntime, WizardState, and RunLogger)

**Status:** ready-for-agent

- [ ] `CandidateInspectionAction` emits `fetch_live_listings_clicked: bool` and `refresh_live_listings_clicked: bool` (keeping `src/optihome/ui/inspection.py` pure presentation with zero adapter/port imports).
- [ ] `render_candidate_inspection_card` accepts `live_listings: LiveListingsState | None` and renders:
  - `IDLE` (uncached): a **"Check live listings"** button scoped to the selected candidate.
  - `READY`: the filtered criteria-matching listings (deal, asking price/deposit + monthly rent, floor space $m^2$, floor, clickable Naver Land URL), a clear message if active listings exist at the building (`total_cached_count > 0`) but none fit the current criteria, the `fetched_at` timestamp, and a **"Refresh listings"** button that busts only this candidate's cache.
  - `UNAVAILABLE`: a clear notice that no Naver Land listings were matched for this building/housing type, plus a **"Refresh listings"** retry option.
  - `FAILED`: a warning with the error detail and a retry button.
- [ ] `src/optihome/app/main.py` handles `fetch_live_listings_clicked` (`force_refresh=False`) and `refresh_live_listings_clicked` (`force_refresh=True`) via `OptiHomeRuntime.fetch_live_listings` with a Streamlit spinner.
- [ ] UI tests in `tests/test_candidate_inspection.py` and `tests/test_streamlit_shell.py` cover all four states (`IDLE`, `READY` with matches and zero matches, `UNAVAILABLE`, `FAILED`) and both button actions.
