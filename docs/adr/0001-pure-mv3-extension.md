# Pure Manifest V3 browser extension on fin.land.naver.com

OptiHome is a 100% client-side Chromium Manifest V3 browser extension (TypeScript + Vite + React in a Shadow DOM) targeting `fin.land.naver.com`, with no backend server and no local MOLIT SQLite database. The extension's background service worker calls TravelTime, Naver Geocoding, and Gemini directly using API keys stored in `chrome.storage.local` (pre-seeded from `.env` in dev builds).

## Considered Options

- **Python/Streamlit client-server app with MOLIT SQLite DB and Playwright scraper**: We originally built this and dropped it because maintaining a separate database, geocoding pipeline, map UI, and brittle Playwright scraping duplicated what Naver Land already renders live in the user's browser.
- **Thin backend proxy for API keys / MOLIT peers**: Adds deployment and operational overhead without enough benefit; same-complex peer medians for `UnitScope` detection can be computed opportunistically from live listings already loaded on `fin.land.naver.com`.
