# 06: Gemini conversational chat bubble driving CriteriaPatch, filters, & overlays

**What to build:** Wire the bottom-right Shadow DOM chat bubble to Gemini in the background service worker so users can narrow down their search in free-form Korean or English. Before each turn, the extension syncs `SearchCriteria` from `fin.land.naver.com`'s current URL so manual filter edits are respected, sends the conversation history and current criteria to Gemini to produce a structured `CriteriaPatch` plus a concise conversational reply (asking brief clarifying follow-ups only when essential criteria are missing or ambiguous), applies the patch, pushes updated filters to `fin.land.naver.com`, updates native Naver Maps commute isochrone overlays, and refreshes inline trap and out-of-zone dimming. The chat UI also shows active criteria chips (with one-click removal) and a quick "Hide traps" toggle.

**Blocked by:** 03: Native Naver Maps isochrone overlay & commute reachability, 04: fin.land.naver.com URL-first filter control & two-way sync, 05: Passive fetch interception, inline Trap badges, & out-of-zone dimming

**Status:** ready-for-agent

- [ ] Sending a message in the Shadow DOM chat bubble syncs current URL filters into `SearchCriteria`, calls Gemini in the background worker with structured output, and applies the returned `CriteriaPatch` incrementally.
- [ ] Applying a turn's patch updates `fin.land.naver.com` filters, redraws required/preferred Naver Maps isochrone overlays, and refreshes trap/out-of-zone listing dimming end-to-end.
- [ ] Active criteria chips (housing types, deals, budget caps, floor space, commute constraints) render in the chat panel and can be removed directly, plus a quick toggle controls `hideTraps`.
- [ ] Missing API keys or API errors (Gemini, TravelTime, Naver Geocoding) surface clear, actionable inline error messages with a link to the extension's Settings view.
- [ ] Unit tests cover Gemini structured-output schema parsing/validation, pre-turn URL sync + patch application, and error-state handling.
