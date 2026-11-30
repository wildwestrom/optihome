# 03: Isolated Headless Playwright Scraper Adapter Using System Helium Browser

**What to build:** Build an isolated, headless Playwright adapter (`src/optihome/adapters/naver_land/`) referencing `twbeatles/naverland-scrapper`'s `fin.land` JSON API contract (`site_contract`, `fin_article_api`, `response_capture`) with zero PySide6/Selenium/Qt dependencies. Launch the system Helium Chromium browser via Playwright's `executable_path`, wire Playwright dependencies cleanly in `pyproject.toml` (and `flake.nix` if needed for Nix/Guix Node driver compatibility), and scrape all active listings for a single candidate's building.

**Blocked by:** 01 (Domain Models, Criteria Filtering, and LiveListingProvider Port)

**Status:** ready-for-agent

- [ ] `playwright` is added to `pyproject.toml` (and any required Nix runtime/driver wiring is added to `flake.nix`) without introducing PySide6, Selenium, or desktop GUI dependencies.
- [ ] Browser executable resolution prefers `OPTIHOME_BROWSER_EXECUTABLE` env var, then `shutil.which("helium")` (resolving `/home/main/.guix-home/profile/bin/helium`), failing with a clear `LiveListingError` if no Chromium executable is found.
- [ ] `NaverLandListingProvider` implements `DiagnosticLiveListingProvider` and scrapes all trade types (`SALE`, `JEONSE`, `WOLSE`) for a single building so the cache receives the complete active listing set:
  - `HousingType.APARTMENT`: resolves Naver `complex_id` near `(candidate.lat, candidate.lon)` matching `candidate.building_name` via `fin.land` bounded-complexes API and fetches active articles.
  - `HousingType.VILLA` and `HousingType.OFFICETEL`: queries small-radius geo markers around `(candidate.lat, candidate.lon)` and matches listings to the candidate's building/location.
  - `HousingType.DETACHED` (or buildings with no Naver Land match): returns an `UNAVAILABLE` result cleanly without raising.
- [ ] Browser lifecycle is cleanly managed (headless, desktop UA matching `fin.land` contract, proper teardown on `close()` / context exit) so no orphan Helium processes remain.
- [ ] Pure parser/normalizer unit tests validate `fin.land` JSON responses (prices in manwon, wolse deposit+rent, area $m^2$, floor info, listing URLs) offline using recorded fixtures, plus an opt-in live smoke test gated behind an env flag.
