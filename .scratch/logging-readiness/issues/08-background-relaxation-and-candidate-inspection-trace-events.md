# 08: Background Relaxation & Candidate Inspection Trace Events

**What to build:** Complete full-run JSONL trace coverage by logging asynchronous background constraint relaxation from worker threads (correlated to the originating `run_id` and `step`) and user-driven `Candidate` pin inspection and qualitative neighborhood assessment through the app orchestration seam.

**Blocked by:** 02 (Move Neighborhood Assessment Execution Behind the App Orchestration Seam), 05 (Surface Ontology and Pipeline Diagnostics Across Lossy Seams), 06 (Core JSONL Run Logger & Lifecycle Trace)

**Status:** ready-for-agent

- [ ] `relaxation_started` and `relaxation_completed` events are emitted from background relaxation worker threads with the originating `run_id` and `step`, recording `RelaxationAction`, `RelaxationMode`, resulting `Candidate` count (or error + traceback), and `duration_ms`.
- [ ] Concurrent writes from background relaxation threads and the main Streamlit thread produce valid, non-interleaved JSONL lines in the same run file.
- [ ] `candidate_selected` events record which `Candidate` the user clicked during inspection, and `neighborhood_assessment` events record cache hit/miss, assessment outcome (or error + traceback), and `duration_ms`.
- [ ] An end-to-end headless test runs a multi-turn journey triggering background relaxation and `Candidate` inspection and asserts that one coherent, chronologically traceable JSONL stream captures the entire run.
