# 01: Persist wizard session across browser refresh

**What to build:** Refreshing the browser preserves the user's full OptiHome search progress — conversation history, active search criteria, candidate results, and current inspection selection — by persisting serialized wizard state in SQLite keyed by a short `?session=<id>` URL query parameter. Starting a new session (or clicking "처음부터 다시") creates a fresh session ID in the URL without carrying over stale state.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] Opening the app without a `session` query parameter creates a new session ID and sets `?session=<id>` in the URL.
- [ ] Every wizard turn, relaxation action, candidate selection, or criteria update persists the serialized wizard state to SQLite under the active session ID.
- [ ] Refreshing the browser with `?session=<id>` restores the exact conversation, criteria, search results, and inspection state from SQLite.
- [ ] Opening an unknown or corrupted `?session=<id>` falls back gracefully to a fresh session without crashing.
- [ ] Clicking "처음부터 다시" clears state and generates a new `?session=<id>` in the URL.
- [ ] Unit/integration tests cover round-trip wizard state serialization, persistence, restoration, and invalid-session recovery.
