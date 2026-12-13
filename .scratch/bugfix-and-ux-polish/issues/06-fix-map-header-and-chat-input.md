# 06: Fix cramped map header and overlapping/non-adapting chat input

**What to build:** Clean up the two layout/input UX bugs: (1) replace the cramped 3-column metric strip above the map so candidate count, matching transaction count, and search outcome never truncate with ellipses, and (2) replace the fixed-height form textarea so the input box grows naturally with multi-line user text and never has a "Press Ctrl+Enter to submit form" tooltip overlapping the text inside the box.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] Above the map, candidate count, matching transaction count, search status, and commute summary render cleanly without clipping or ellipsis truncation at standard desktop viewport widths.
- [ ] The wizard input box adapts its height to multi-line text input instead of staying locked at a tiny fixed pixel height.
- [ ] No browser or Streamlit submit-hint tooltip ("Press Ctrl+Enter to submit form") overlaps typed text or placeholder text inside the input box.
- [ ] Submitting text via button or keyboard shortcut continues to clear the input and advance the wizard cleanly.
