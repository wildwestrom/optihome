# 03: Consolidate Canonical Domain Serialization

**What to build:** Replace the four separate, drifting private serializers for `SearchCriteria`, `Budget`, `CommuteConstraint`, `Candidate`, and `RelaxationAction` state with a single canonical domain-to-dict serialization module. All LLM prompt builders, classifier state summarizers, cache key normalizers, and future JSONL log emitters share one consistent serialized schema.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] One canonical serialization module converts domain types (`SearchCriteria`, `Budget`, `CommuteConstraint`, `Priority`, `HousingType`, `Deal`, `Candidate`, `Precision`, `SearchOutcome`, `RelaxationAction`, `RelaxationMode`) to deterministic JSON-safe dicts.
- [ ] The Gemini wizard adapter, Gemini neighborhood assessor adapter, Jev classifier adapter, and SQLite cache key normalizer all use the canonical serializer rather than maintaining private copies.
- [ ] Serialized field names are consistent across adapters and stable for deterministic cache keying and JSONL log records.
- [ ] Tests verify the canonical serializer interface directly and confirm existing adapter and cache tests remain green.
