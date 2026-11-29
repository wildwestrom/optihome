# 09: Candidate Pin Inspection Card (User-Driven Attributes Only)

**What to build:** Clicking any `Candidate` pin on the `streamlit-folium` map displays a focused inspection card tailored strictly to the attributes the user actually cared about during the wizard (e.g., price and `Deal`, `FloorSpace`, `HousingType`, commute fit against their `CommuteConstraint`s, and a subtle caveat when geocoding `Precision` is approximate such as `dong` or `road`), avoiding cluttered summary statistics. Include a clean extension seam on the inspection card for future qualitative neighborhood assessment (Feature 4).

**Blocked by:** 05 (Single-POI Commute & Budget Search Rendered on the Map), 07 (Adaptive Guided Wizard with Open-Ended Parsing (Gemini Flash) & Routing (Jev))

**Status:** ready-for-agent

- [ ] Clicking a `Candidate` pin on the map selects that `Candidate` and displays its detail card in the workspace.
- [ ] The detail card surfaces only the attributes relevant to the user's answered questions and active constraints (no unrequested statistical summaries).
- [ ] Approximate geocoding `Precision` values (`dong`, `road`) are clearly noted on the detail card.
- [ ] A clean interface seam exists for plugging in an optional qualitative neighborhood assessment panel for the selected `Candidate` in a later phase.
