# 04: Highlight `required ∩ preferred` commute overlap & fix duplicate-label merge

**What to build:** When a user enters both required and preferred commute destinations, keep `Priority.preferred` non-filtering (`filterReachable_preferredNeverFilters` in `Spec.Commute`) while visually highlighting the overlapping `required ∩ preferred` polygon on the map so the user can immediately see the sweet-spot zone. Also fix commute-constraint merging so two distinct destinations assigned the same label (for example, two `"직장"` locations) are both preserved instead of overwriting each other.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] When at least one `Priority.required` and one `Priority.preferred` isochrone exist and overlap, the map renders a distinct highlighted overlap polygon for their intersection (with a clear legend/layer label) in addition to the individual isochrones.
- [ ] `Priority.preferred` constraints still never filter out candidates (matching `filterReachable_preferredNeverFilters`).
- [ ] Entering a second commute destination whose LLM-assigned label matches an existing destination with a different address adds a second constraint (disambiguating the label if needed) instead of overwriting the first.
- [ ] Updating an existing destination (same address or explicit modification of an existing destination) still updates that constraint cleanly without creating duplicates.
- [ ] Tests cover both `required ∩ preferred` overlap geometry/rendering and duplicate-label commute merging.
