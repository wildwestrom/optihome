# 07: Adaptive Guided Wizard with Open-Ended Parsing (Gemini Flash) & Routing (Jev)

**What to build:** Turn the interface into a focused **guided wizard** (not a chatbot log next to a map) where the map stays prominent and the user progresses through adaptive single-step wizard cards with open-ended text input. On each turn, **Gemini Flash** (behind an `LLMClient` interface) parses the user's free-text reply into as many structured constraint updates as possible (`Budget`, `CommuteConstraint`, `HousingType`, `Deal`, `minFloorSpace`) and phrases the next wizard prompt; **Jev** (TypeSafe SDK behind a `Classifier` interface, with no fallback) selects the next unanswered question topic whenever `SearchOutcome` is `tooMany`. When no unanswered topics remain, `resolveOutcome` transitions `tooMany` to `targetReached` and presents the ranked results. Session state lives in `st.session_state`.

**Blocked by:** 05 (Single-POI Commute & Budget Search Rendered on the Map)

**Status:** ready-for-agent

- [ ] The UI presents a guided wizard step card alongside the persistent map rather than a scrolling chat transcript, accepting open-ended text input.
- [ ] A single free-text user reply that mentions multiple constraints (e.g., workplace, budget, deal type, and floor space) populates all mentioned fields in one turn via `LLMClient` (Gemini Flash).
- [ ] When `SearchOutcome` is `tooMany` and unanswered topics remain, `Classifier` (TypeSafe SDK / Jev) chooses the next question topic and Gemini Flash generates the focused wizard prompt for it.
- [ ] When `SearchOutcome` is `tooMany` and all topics are exhausted, `resolveOutcome` transitions to `targetReached` and displays the ranked results while keeping all points visible on the map.
- [ ] The map and active constraints update live after every wizard step, with automated tests covering the turn state machine using mocked `LLMClient` and `Classifier` implementations.
