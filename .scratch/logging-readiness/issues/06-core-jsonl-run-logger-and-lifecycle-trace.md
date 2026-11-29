# 06: Core JSONL Run Logger & Lifecycle Trace

**What to build:** Introduce a lightweight, JSONL-only run logger that writes one file per wizard session (`<timestamp>_<run_id>.jsonl` under a gitignored `logs/` directory, overridable via `OPTIHOME_LOG_DIR`) using a uniform event envelope (`ts`, `run_id`, `step`, `event`, `duration_ms`, `payload`). Wire it into the runtime composition module so every wizard session immediately produces an inspectable trace covering run start, "Start over" resets, each user turn (full user text, canonical criteria snapshot, `SearchOutcome`, assistant prompt), and unhandled/caught errors with full tracebacks.

**Blocked by:** 01 (Extract a Single Runtime Composition Module), 03 (Consolidate Canonical Domain Serialization)

**Status:** ready-for-agent

- [ ] A run logger module writes one `.jsonl` file per `run_id` under `logs/` (gitignored, overridable via `OPTIHOME_LOG_DIR`), guarding every write with a `threading.Lock` and flushing after every line.
- [ ] Every emitted line uses the uniform envelope (`ts`, `run_id`, `step`, `event`, `duration_ms`, `payload`) and serializes domain state via the canonical domain serializer.
- [ ] Run lifecycle (`run_started`, `run_reset`), turn lifecycle (`turn_started`, `turn_completed`), and `error` events (including exception class, message, and full traceback) are emitted for every session.
- [ ] Log-write failures in live Streamlit sessions are handled best-effort and never crash the app; an in-memory test sink fails strictly on serialization errors.
- [ ] A headless test drives a multi-turn wizard session plus "Start over" through the runtime and asserts that valid JSONL records are emitted with distinct `run_id`s and intact envelopes.
