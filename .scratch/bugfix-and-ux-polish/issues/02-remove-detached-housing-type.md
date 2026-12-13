# 02: Remove `HousingType.detached` across domain, filters, LLM, and UI

**What to build:** Align the application with the Lean spec (`Spec.Housing`) by removing `detached` (`단독·다가구`) from `HousingType` so OptiHome exclusively supports `apartment`, `villa`, and `officetel` (matching Naver Land's complex-based live listing support). Detached-house records never enter candidate results, relaxation suggestions, LLM extraction, or UI labels.

**Blocked by:** None (can start immediately)

**Status:** done

- [x] `HousingType` contains only `apartment`, `villa`, and `officetel` (no `detached` member).
- [x] Historical transaction queries and `Candidate.fromTransactions` exclude detached-house records before candidates are built.
- [x] Constraint relaxation (`broadenHousingTypes`) only considers `apartment`, `villa`, and `officetel`.
- [x] LLM constraint-extraction schemas and prompts no longer emit `detached`, and politely inform the user if they explicitly ask for detached houses.
- [x] All UI labels, badges, and filter displays omit `단독·다가구`.
- [x] Existing and updated tests pass with no remaining references to `HousingType.DETACHED`.
