# 08: Concurrent Background Constraint Relaxation (`tooFew` Flow)

**What to build:** Implement the sparse-results (`SearchOutcome.tooFew`, including `0` candidates from non-intersecting `required` isochrones) wizard flow. While keeping the current `Candidate` points visible on the map, the wizard tells the user that results are sparse and asks via open-ended text what areas they are willing to compromise on — while **concurrently firing off background constraint easing** using `RelaxationAction`s (`expandCommute`, `increaseBudget`, `broadenHousingTypes`, `broadenDeals`, `lowerMinFloorSpace`) and `RelaxationMode` (`propose` vs `autoApply`) chosen dynamically by Jev. Once background easing completes, the wizard reports what was eased and how many additional `Candidate`s were found, letting the user accept the eased constraints or keep specific constraints locked via open-ended text.

**Blocked by:** 06 (Multi-POI `CommuteConstraint` Intersection & `preferred` Ranking), 07 (Adaptive Guided Wizard with Open-Ended Parsing (Gemini Flash) & Routing (Jev))

**Status:** ready-for-agent

- [ ] When `SearchOutcome` is `tooFew` (including `0` candidates from empty `required` isochrone intersection), the wizard displays the current points on the map, explains results are sparse, and prompts the user in open-ended text for compromise preferences.
- [ ] Concurrently in the background, the pipeline evaluates Jev-selected `RelaxationAction`s (respecting Jev's `RelaxationMode` choice) without blocking the initial prompt.
- [ ] Once background easing returns additional `Candidate`s, the wizard reports the specific constraints eased and the new result count, updating the map and asking whether the user wants to accept or revert/lock specific constraints.
- [ ] User replies choosing to keep or revert specific constraints are parsed into structured updates and immediately reflected on the map.
- [ ] Automated tests verify sparse-result triggering, background relaxation state transitions, and reverting/locking constraints.
