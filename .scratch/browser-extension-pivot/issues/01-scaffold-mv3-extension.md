# 01: Delete legacy Python stack & scaffold MV3 extension tracer bullet

**What to build:** Remove the obsolete Python/Streamlit/MOLIT/Playwright client-server codebase and replace it with a buildable TypeScript + Vite + React Chromium Manifest V3 browser extension targeting `fin.land.naver.com` (per ADR 0001). Loading the unpacked build in Chromium renders a collapsible Shadow DOM chat bubble in the bottom-right corner of `fin.land.naver.com/map`, provides a minimal Options/Settings page for inspecting and overriding API keys (`GEMINI_API_KEY`, `TRAVELTIME_APP_ID`, `TRAVELTIME_API_KEY`, `X-NCP-APIGW-API-KEY-ID`, `X-NCP-APIGW-API-KEY`) pre-seeded from `.env` in dev builds into `chrome.storage.local`, and verifies end-to-end message passing between the Shadow DOM UI, isolated content script, `MAIN`-world bridge, and background service worker.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] Obsolete Python app, Streamlit UI, MOLIT data layer, Playwright scraper, and Python test/project files are removed while keeping `spec/` (`lake build` still passes) and `docs/adr/`.
- [ ] Extension builds cleanly as a Chromium Manifest V3 bundle with TypeScript, Vite, React, and Vitest configured and passing.
- [ ] Opening `fin.land.naver.com/map` with the unpacked extension loaded mounts a collapsible bottom-right chat bubble inside a Shadow DOM with isolated styles.
- [ ] Dev builds pre-seed API keys from `.env` into `chrome.storage.local`, and the Options/Settings view lets the user inspect and override them at runtime.
- [ ] Round-trip messaging works across Shadow DOM UI ↔ content script ↔ `MAIN`-world bridge ↔ background service worker.
- [ ] `README.md` is updated to document the MV3 extension setup, build, and test commands (preserving the Spec Reading Order section).
