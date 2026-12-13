# 07: Editable manual search-criteria panel synced with chat wizard

**What to build:** Turn the read-only "현재 검색 조건" card in the left column into an interactive manual criteria editor — allowing users to add/edit/remove commute destinations (address, max travel minutes, transport mode, `required`/`preferred` toggle), select `HousingType`s, choose `Deal` type, set `Budget` caps, set minimum floor space, and choose `SortCriterion` — bidirectionally synced with the conversational wizard so users can freely mix chat and manual adjustments.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] Users can manually add, edit, and remove commute constraints (destination, max travel minutes, transport mode, `required` vs `preferred`) directly in the left-column criteria panel.
- [ ] Users can manually edit housing types, deal type (`sale` / `jeonse` / `wolse`), budget caps, minimum floor space, and sort order directly in the panel.
- [ ] Applying manual changes updates the same underlying search criteria used by the chat wizard, re-runs the search immediately, and refreshes the map and ranked results.
- [ ] Subsequent natural-language turns in the chat wizard see and preserve the manually edited criteria, and chat updates immediately reflect in the manual controls.
- [ ] Unit/integration tests verify bidirectional sync between manual criteria updates and conversational wizard turns.
