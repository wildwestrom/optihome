# OptiHome

Conversational housing search assistant for Korea. OptiHome combines an adaptive guided wizard with an interactive map to help you narrow down residential complexes by budget, commute reachability, and neighborhood fit.

## Features

- **Adaptive guided search**: Iteratively collects housing type, deal structure (매매 / 전세 / 월세), budget, floor space, and commute constraints until a manageable set of candidates remains, with automatic relaxation suggestions when constraints are too tight.
- **Commute isochrone filtering**: Geocodes destinations via Naver / TravelTime and intersects travel-time isochrones to filter housing complexes by real transit or driving reachability.
- **MOLIT transaction database**: Filters historical real-estate transactions stored in SQLite and aggregates them into ranked residential complex candidates.
- **Live listings & neighborhood inspection**: Fetches live Naver Land listings via Playwright and generates LLM-backed neighborhood assessments when inspecting a candidate.
- **Interactive map UI**: Built with Streamlit and Folium to visualize commute zones, candidate markers, and detailed inspection cards side by side.

## Prerequisites

1. **Python & dependencies**: Python 3.11+ managed with `uv`. Install dependencies from the repository root:
   ```bash
   uv sync
   ```
   *(If you use Nix + direnv, `direnv allow` or `nix develop` provides Python and `uv`.)*

2. **Environment variables**: Create a `.env` file in the repository root with the required API credentials:
   - `GEMINI_API_KEY` *(and optionally `ANTHROPIC_API_KEY` as a fallback LLM backend)*
   - `TYPESAFE_API_KEY`
   - `TRAVELTIME_APP_ID` and `TRAVELTIME_API_KEY`
   - `X-NCP-APIGW-API-KEY-ID` and `X-NCP-APIGW-API-KEY` *(Naver Geocoder)*

3. **Housing database**: Ensure the MOLIT SQLite database exists under `data_layer/data/molit/db/`. If needed, build it with:
   ```bash
   uv run python data_layer/scripts/build_housing_db.py
   ```

4. **Browser for live listings**: Install Playwright's Chromium binary once:
   ```bash
   uv run playwright install chromium
   ```

## How to Run

Launch the Streamlit app from the repository root:

```bash
uv run streamlit run src/optihome/app/main.py
```

## Development

Run the test suite, linter, and type checker with `uv`:

```bash
uv run pytest
uv run ruff check .
uv run mypy
```

## Project Structure

- `src/optihome/domain/` — Core domain models, search criteria, relaxation logic, and serialization.
- `src/optihome/ports/` — Service interfaces for geocoding, isochrones, housing data, LLMs, classifiers, and live listings.
- `src/optihome/adapters/` — External service integrations (Naver, TravelTime, Gemini/Anthropic, Playwright, SQLite cache, MOLIT DB).
- `src/optihome/app/` — Runtime composition, search service, wizard controller, and Streamlit entrypoint (`main.py`).
- `src/optihome/ui/` — Streamlit and Folium UI components.
- `data_layer/` — MOLIT data ingestion, geocoding, and SQLite database build scripts.
- `spec/` — Formal Lean 4 domain specification.
- `tests/` — Unit and integration test suite.

## Spec Reading Order

The core domain model lives in `spec/Spec/`, read in dependency order:

1. `spec/Spec/Lemma.lean` — Helper `lemma` macro for proof plumbing.
2. `spec/Spec/Housing.lean` — Housing building categories (`HousingType`), deal structures (`Deal`), lease durations (`LeaseTerm`), unit scopes (`UnitScope`), and geocoding accuracy (`Precision`).
3. `spec/Spec/Budget.lean` — Floor space, spending caps (`Budget`), historical transactions (`Transaction`), lease-term classification (`classifyLeaseTerm`), unit-scope classification (`effectiveMonthlyCost240`, `classifyUnitScope`), and budget matching.
4. `spec/Spec/Candidate.lean` — Filtering (including default short-term and partial-unit rental exclusion) and grouping transactions into deduplicated `Candidate`s.
5. `spec/Spec/Commute.lean` — Required vs. preferred commute constraints (`Priority`, `CommuteConstraint`) and reachability filtering.
6. `spec/Spec/Outcome.lean` — Search result bands (`SearchOutcome`) and topic-exhaustion resolution.
7. `spec/Spec/Relaxation.lean` — Constraint relaxation actions (`RelaxationAction`) and application modes (`RelaxationMode`).
8. `spec/Spec/Sorting.lean` — Candidate presentation ordering (`SortCriterion`).
9. `spec/Spec/LiveVerification.lean` — Live-listing pre-verification (`liveScanCap`, `verifyLiveListings`) and post-verification outcome classification (`classifyVerifiedOutcome`).

## License

MIT — see [LICENSE](LICENSE).
