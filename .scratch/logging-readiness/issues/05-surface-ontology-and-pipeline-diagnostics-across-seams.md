# 05: Surface Ontology and Pipeline Diagnostics Across Lossy Seams

**What to build:** Preserve and correlate the diagnostic signals needed to troubleshoot ontology gaps and `SearchOutcome.tooFew` runs across every pipeline seam, rather than silently dropping them before they reach observability or error handling. Propagate `run_id` and `step_number` into search execution and background relaxation worker threads, and retain full exception types and tracebacks before converting failures into user-facing messages.

**Blocked by:** 01 (Extract a Single Runtime Composition Module), 04 (Unify Shared Gemini and TravelTime Adapter Plumbing)

**Status:** ready-for-agent

- [ ] Classifier diagnostics retain per-label confidence and probabilities alongside the selected routing decision.
- [ ] Geocoder, isochrone, and cache seams expose which geocoder provider matched (e.g., primary vs fallback), whether each lookup was a cache hit or miss, and summarized GeoJSON geometry metrics (polygon/ring count, vertex count, bounding box) instead of raw coordinates.
- [ ] Housing query and `Candidate.fromTransactions` filtering expose funnel counts: raw records in polygon, records excluded for un-geocoded `Precision`, and both sequential cascade counts and independent per-filter failure counts (`HousingType`, `Deal`, `Budget`, `FloorSpace`).
- [ ] LLM parsing diagnostics record raw model output and any silently dropped fields (such as blank commute queries or non-positive numeric bounds).
- [ ] `run_id` and `step_number` propagate through search execution and background relaxation worker threads, and error handlers preserve full exception types and tracebacks before formatting UI error messages.
- [ ] Tests verify diagnostic payloads, filter-funnel counts, and background-thread run correlation across the deepened seams.
