# 04: Unify Shared Gemini and TravelTime Adapter Plumbing

**What to build:** Extract shared internal modules for Gemini structured-JSON invocation and TravelTime client initialization so environment/client setup, model configuration, latency measurement, raw-response capture before Pydantic validation, and error wrapping live in one choke point instead of being duplicated across four adapters.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] A single shared internal Gemini structured-JSON module owns client initialization, model configuration, structured JSON generation, raw text capture, Pydantic validation, latency timing, and error wrapping for both the wizard LLM adapter and the neighborhood assessor adapter.
- [ ] The cross-import between the two Gemini adapters is removed.
- [ ] A shared internal TravelTime client helper owns client initialization and credential error wrapping for both the TravelTime geocoder and isochrone provider.
- [ ] Lazy environment loading (`load_dotenv()`) is centralized rather than repeated across individual external adapters.
- [ ] Existing adapter tests pass and new tests verify raw-response and validation-error handling through the unified interfaces.
