# 07: AI, Routing & Search Pipeline Trace Events

**What to build:** Emit structured JSONL trace events for every AI, routing, and spatial-search step inside a wizard turn so ontology gaps, unexpected routing, and `SearchOutcome.tooFew` results can be diagnosed directly from a single run file.

**Blocked by:** 04 (Unify Shared Gemini and TravelTime Adapter Plumbing), 05 (Surface Ontology and Pipeline Diagnostics Across Lossy Seams), 06 (Core JSONL Run Logger & Lifecycle Trace)

**Status:** ready-for-agent

- [ ] `llm_call` events record operation name, model, full prompt payload, raw response text, parsed output, any silently dropped fields, validation/API errors, and `duration_ms`.
- [ ] `classifier_call` events record operation name, canonical input summary, winning label, full per-label probability map, confidence, and `duration_ms`.
- [ ] `geocode` events record the query, matched provider (primary vs fallback), cache hit/miss, result coordinates/precision, and `duration_ms`.
- [ ] `isochrone` events record the destination, max travel minutes, cache hit/miss, summarized GeoJSON geometry metrics (polygon/ring count, vertex count, bounding box — never raw coordinates), and `duration_ms`.
- [ ] `search_completed` events record raw polygon transaction count, un-geocoded (`Precision.NONE`) drop count, both sequential cascade and independent per-filter failure counts (`HousingType`, `Deal`, `Budget`, `FloorSpace`), resulting `Candidate` count, `SearchOutcome`, and `duration_ms`.
- [ ] Headless integration tests verify that a full search turn emits all expected pipeline events with accurate funnel counts and summarized geometry into the in-memory JSONL sink.
