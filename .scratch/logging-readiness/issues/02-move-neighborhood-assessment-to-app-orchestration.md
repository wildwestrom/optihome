# 02: Move Neighborhood Assessment Execution Behind the App Orchestration Seam

**What to build:** Make the `Candidate` inspection UI pure presentation that returns a user action when qualitative neighborhood assessment is requested (matching the wizard UI's action-returning pattern). Move neighborhood assessment execution, caching, and error handling behind the app orchestration seam so every external call in a full run flows through app orchestration and can be observed and logged in one place.

**Blocked by:** 01 (Extract a Single Runtime Composition Module)

**Status:** ready-for-agent

- [ ] The `Candidate` inspection UI no longer imports the neighborhood assessor port or executes external calls inside a render function.
- [ ] Requesting a neighborhood assessment returns a user action to app orchestration, which invokes the assessor, handles `NeighborhoodAssessmentError`, and passes the resulting assessment or error state back for display.
- [ ] The duplicate UI session-state assessment cache and test-only eager panel factory are removed in favor of the single cache and orchestration seam.
- [ ] Both production and tests cross the same app orchestration interface for `Candidate` inspection and neighborhood assessment, with all tests passing.
