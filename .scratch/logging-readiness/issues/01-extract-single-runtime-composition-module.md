# 01: Extract a Single Runtime Composition Module

**What to build:** Consolidate all adapter wiring, a single shared cache instance, and run lifecycle management (`run_id`, reset on "Start over", and clean background relaxation thread-pool shutdown) behind one deep runtime composition module. The Streamlit shell becomes a thin UI caller over that single interface, and headless integration tests can instantiate the runtime directly to drive a full multi-turn `Candidate` search and relaxation run without Streamlit.

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] A single runtime composition module constructs and wires the wizard controller, `Candidate` search module, neighborhood assessor, and all external adapters behind one interface.
- [x] All cached adapters share a single SQLite API cache instance rather than instantiating separate cache objects.
- [x] Each wizard session carries a `run_id` that resets cleanly on "Start over", and the runtime exposes a clean shutdown hook that closes the background relaxation worker pool.
- [x] The Streamlit entrypoint no longer imports concrete external adapters directly and delegates runtime construction to the composition module.
- [x] A headless integration test exercises a full run through the runtime interface using local/test adapters, and all existing tests remain green.
