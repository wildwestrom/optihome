import Spec.Lemma
import Spec.Commute

/-- How matching housing candidates are ordered for presentation. -/
inductive SortCriterion where
  /-- Default relevance ordering based on matched preferred commute constraints and transaction volume. -/
  | default
  /-- Fastest commute, optionally targeting a single destination label or otherwise minimizing the maximum travel time across active commute constraints with ties broken by total travel time. -/
  | shortestCommute (destinationLabel : Option String)
  /-- Lowest price grouped by deal type, ordering wolse first by monthly rent then deposit, followed by jeonse and sale by amount. -/
  | lowestPrice
  /-- Largest exclusive floor space, with missing floor space placed last. -/
  | largestFloorSpace
  deriving BEq, DecidableEq, Repr

private def defaultActiveConstraints (constraints : List CommuteConstraint) : List CommuteConstraint :=
  let required := constraints.filter (fun c => decide (c.priority = Priority.required))
  if required.isEmpty then
    constraints.filter (fun c => decide (c.priority = Priority.preferred))
  else
    required

private def activeCommuteConstraints
    (constraints : List CommuteConstraint)
    (destinationLabel : Option String) : List CommuteConstraint :=
  match destinationLabel with
  | none => defaultActiveConstraints constraints
  | some label =>
    let targeted := constraints.filter (fun c => decide (c.label = label))
    if targeted.isEmpty then
      defaultActiveConstraints constraints
    else
      targeted

private def aggregateTravelTimes
    (travelMinutes : Nat → CommuteConstraint → Option Nat)
    (locationId : Nat) : List CommuteConstraint → Option (Nat × Nat)
  | [] => none
  | [c] =>
    match travelMinutes locationId c with
    | none => none
    | some t => some (t, t)
  | c :: rest =>
    match travelMinutes locationId c, aggregateTravelTimes travelMinutes locationId rest with
    | some t, some (mx, sm) => some (Nat.max t mx, t + sm)
    | _, _ => none

/-- Computes the minimax-then-sum commute ranking key for a location across the active commute constraints, returning none when no constraints apply or any active travel time is missing. The `travelMinutes` parameter is a stand-in for travel times computed by the shell. -/
def commuteKey
    (travelMinutes : Nat → CommuteConstraint → Option Nat)
    (constraints : List CommuteConstraint)
    (destinationLabel : Option String)
    (locationId : Nat) : Option (Nat × Nat) :=
  aggregateTravelTimes travelMinutes locationId (activeCommuteConstraints constraints destinationLabel)

private def preferredMatchCount
    (satisfies : Nat → CommuteConstraint → Bool)
    (constraints : List CommuteConstraint)
    (locationId : Nat) : Nat :=
  (constraints.filter (fun c =>
    decide (c.priority = Priority.preferred) && satisfies locationId c)).length

private def compareNatAsc (a b : Nat) : Ordering :=
  if a < b then .lt else if a = b then .eq else .gt

private def compareNatDesc (a b : Nat) : Ordering :=
  compareNatAsc b a

private def compareOptionSomeFirst (cmp : α → α → Ordering) : Option α → Option α → Ordering
  | some a, some b => cmp a b
  | some _, none => .lt
  | none, some _ => .gt
  | none, none => .eq

private def compareDefault
    (satisfies : Nat → CommuteConstraint → Bool)
    (constraints : List CommuteConstraint)
    (a b : Candidate) : Ordering :=
  (compareNatDesc (preferredMatchCount satisfies constraints a.locationId)
                  (preferredMatchCount satisfies constraints b.locationId)).then
    (compareNatDesc a.transactionCount b.transactionCount)

private def priceTuple (c : Candidate) : Nat × Nat × Nat :=
  match c.deal with
  | .wolse => (0, c.latestMonthlyRentManwon, c.latestAmountManwon)
  | .jeonse => (1, c.latestAmountManwon, 0)
  | .sale => (2, c.latestAmountManwon, 0)

private def compareLowestPrice (a b : Candidate) : Ordering :=
  let (d1, p1, q1) := priceTuple a
  let (d2, p2, q2) := priceTuple b
  (compareNatAsc d1 d2).then ((compareNatAsc p1 p2).then (compareNatAsc q1 q2))

private def compareCommuteKey : Option (Nat × Nat) → Option (Nat × Nat) → Ordering :=
  compareOptionSomeFirst (fun p q => (compareNatAsc p.1 q.1).then (compareNatAsc p.2 q.2))

private def compareLargestFloorSpace (a b : Candidate) : Ordering :=
  compareOptionSomeFirst compareNatDesc a.latestFloorSpace b.latestFloorSpace

private def compareCandidates
    (criterion : SortCriterion)
    (satisfies : Nat → CommuteConstraint → Bool)
    (travelMinutes : Nat → CommuteConstraint → Option Nat)
    (constraints : List CommuteConstraint)
    (a b : Candidate) : Ordering :=
  match criterion with
  | .default => compareDefault satisfies constraints a b
  | .shortestCommute destinationLabel =>
    (compareCommuteKey
      (commuteKey travelMinutes constraints destinationLabel a.locationId)
      (commuteKey travelMinutes constraints destinationLabel b.locationId)).then
      (compareDefault satisfies constraints a b)
  | .lowestPrice =>
    (compareLowestPrice a b).then (compareDefault satisfies constraints a b)
  | .largestFloorSpace =>
    (compareLargestFloorSpace a b).then (compareDefault satisfies constraints a b)

private def insertBy (le : α → α → Bool) (x : α) : List α → List α
  | [] => [x]
  | y :: ys =>
    if le x y then
      x :: y :: ys
    else
      y :: insertBy le x ys

private def insertionSortBy (le : α → α → Bool) : List α → List α
  | [] => []
  | x :: xs => insertBy le x (insertionSortBy le xs)

/-- Sorts housing candidates stably according to the chosen criterion, breaking ties by default relevance ordering and preserving input order on exact ties. The `satisfies` and `travelMinutes` parameters are stand-ins for commute data computed by the shell. -/
def sortCandidates
    (criterion : SortCriterion)
    (satisfies : Nat → CommuteConstraint → Bool)
    (travelMinutes : Nat → CommuteConstraint → Option Nat)
    (constraints : List CommuteConstraint)
    (candidates : List Candidate) : List Candidate :=
  let le a b := (compareCandidates criterion satisfies travelMinutes constraints a b) != .gt
  insertionSortBy le candidates

private lemma insertBy_perm (le : α → α → Bool) (x : α) (ys : List α) :
    List.Perm (insertBy le x ys) (x :: ys) := by
  induction ys with
  | nil =>
    exact List.Perm.refl _
  | cons y ys ih =>
    unfold insertBy
    split
    · exact List.Perm.refl _
    · exact (List.Perm.cons y ih).trans (List.Perm.swap x y ys)

private lemma insertionSortBy_perm (le : α → α → Bool) (xs : List α) :
    List.Perm (insertionSortBy le xs) xs := by
  induction xs with
  | nil =>
    exact List.Perm.refl _
  | cons x xs ih =>
    unfold insertionSortBy
    exact (insertBy_perm le x _).trans (List.Perm.cons x ih)

theorem sortCandidates_perm
    (criterion : SortCriterion)
    (satisfies : Nat → CommuteConstraint → Bool)
    (travelMinutes : Nat → CommuteConstraint → Option Nat)
    (constraints : List CommuteConstraint)
    (candidates : List Candidate) :
    List.Perm (sortCandidates criterion satisfies travelMinutes constraints candidates) candidates :=
  insertionSortBy_perm _ candidates

theorem sortCandidates_length
    (criterion : SortCriterion)
    (satisfies : Nat → CommuteConstraint → Bool)
    (travelMinutes : Nat → CommuteConstraint → Option Nat)
    (constraints : List CommuteConstraint)
    (candidates : List Candidate) :
    (sortCandidates criterion satisfies travelMinutes constraints candidates).length = candidates.length :=
  (sortCandidates_perm criterion satisfies travelMinutes constraints candidates).length_eq

private structure IsTotalOrderCmp (cmp : α → α → Ordering) : Prop where
  swap : ∀ a b, (cmp a b).swap = cmp b a
  trans_le : ∀ a b c, cmp a b ≠ .gt → cmp b c ≠ .gt → cmp a c ≠ .gt
  trans_lt_le : ∀ a b c, cmp a b = .lt → cmp b c ≠ .gt → cmp a c = .lt
  trans_le_lt : ∀ a b c, cmp a b ≠ .gt → cmp b c = .lt → cmp a c = .lt

private lemma isTotalOrderCmp_natAsc : IsTotalOrderCmp compareNatAsc where
  swap a b := by
    unfold compareNatAsc
    by_cases h1 : a < b
    · have h2 : ¬ b < a := by omega
      have h3 : ¬ b = a := by omega
      simp [h1, h2, h3, Ordering.swap]
    · by_cases h2 : a = b
      · subst h2
        simp [Ordering.swap]
      · have h3 : b < a := by omega
        simp [h1, h2, h3, Ordering.swap]
  trans_le a b c hab hbc := by
    unfold compareNatAsc at hab hbc ⊢
    by_cases h1 : a < b <;> by_cases h2 : b < c
    · have h3 : a < c := by omega
      simp [h3]
    · by_cases h2e : b = c
      · have h3 : a < c := by omega
        simp [h3]
      · simp [h2, h2e] at hbc
    · by_cases h1e : a = b
      · have h3 : a < c := by omega
        simp [h3]
      · simp [h1, h1e] at hab
    · by_cases h1e : a = b
      · by_cases h2e : b = c
        · subst h1e; subst h2e; simp
        · simp [h2, h2e] at hbc
      · simp [h1, h1e] at hab
  trans_lt_le a b c hab hbc := by
    unfold compareNatAsc at hab hbc ⊢
    by_cases h1 : a < b
    · by_cases h2 : b < c
      · have h3 : a < c := by omega
        simp [h3]
      · by_cases h2e : b = c
        · have h3 : a < c := by omega
          simp [h3]
        · simp [h2, h2e] at hbc
    · by_cases h1e : a = b <;> simp [h1, h1e] at hab
  trans_le_lt a b c hab hbc := by
    unfold compareNatAsc at hab hbc ⊢
    by_cases h2 : b < c
    · by_cases h1 : a < b
      · have h3 : a < c := by omega
        simp [h3]
      · by_cases h1e : a = b
        · have h3 : a < c := by omega
          simp [h3]
        · simp [h1, h1e] at hab
    · by_cases h2e : b = c <;> simp [h2, h2e] at hbc

private lemma isTotalOrderCmp_natDesc : IsTotalOrderCmp compareNatDesc where
  swap a b := isTotalOrderCmp_natAsc.swap b a
  trans_le a b c hab hbc := by
    have h1 : compareNatAsc b a ≠ .gt := hab
    have h2 : compareNatAsc c b ≠ .gt := hbc
    exact isTotalOrderCmp_natAsc.trans_le c b a h2 h1
  trans_lt_le a b c hab hbc := by
    have h1 : compareNatAsc b a = .lt := hab
    have h2 : compareNatAsc c b ≠ .gt := hbc
    exact isTotalOrderCmp_natAsc.trans_le_lt c b a h2 h1
  trans_le_lt a b c hab hbc := by
    have h1 : compareNatAsc b a ≠ .gt := hab
    have h2 : compareNatAsc c b = .lt := hbc
    exact isTotalOrderCmp_natAsc.trans_lt_le c b a h2 h1

private lemma isTotalOrderCmp_comp {cmp : β → β → Ordering} (h : IsTotalOrderCmp cmp) (f : α → β) :
    IsTotalOrderCmp (fun a b => cmp (f a) (f b)) where
  swap a b := h.swap (f a) (f b)
  trans_le a b c := h.trans_le (f a) (f b) (f c)
  trans_lt_le a b c := h.trans_lt_le (f a) (f b) (f c)
  trans_le_lt a b c := h.trans_le_lt (f a) (f b) (f c)

private lemma isTotalOrderCmp_then
    {cmp1 cmp2 : α → α → Ordering}
    (h1 : IsTotalOrderCmp cmp1)
    (h2 : IsTotalOrderCmp cmp2) :
    IsTotalOrderCmp (fun a b => (cmp1 a b).then (cmp2 a b)) where
  swap a b := by
    have hs1 := h1.swap a b
    have hs2 := h2.swap a b
    cases hc1 : cmp1 a b <;> rw [hc1] at hs1
    · simp only [Ordering.then, ← hs1, Ordering.swap]
    · simp only [Ordering.then, ← hs1]
      exact hs2
    · simp only [Ordering.then, ← hs1, Ordering.swap]
  trans_le a b c hab hbc := by
    cases h1ab : cmp1 a b <;> cases h1bc : cmp1 b c
    · have h1ac := h1.trans_lt_le a b c h1ab (by rw [h1bc]; decide)
      simp [Ordering.then, h1ac]
    · have h1ac := h1.trans_lt_le a b c h1ab (by rw [h1bc]; decide)
      simp [Ordering.then, h1ac]
    · simp [Ordering.then, h1bc] at hbc
    · have h1ac := h1.trans_le_lt a b c (by rw [h1ab]; decide) h1bc
      simp [Ordering.then, h1ac]
    · simp only [Ordering.then, h1ab, h1bc] at hab hbc
      have h1ac_le := h1.trans_le a b c (by rw [h1ab]; decide) (by rw [h1bc]; decide)
      cases h1ac : cmp1 a c
      · simp [Ordering.then]
      · simp only [Ordering.then]
        exact h2.trans_le a b c hab hbc
      · exact absurd h1ac h1ac_le
    · simp [Ordering.then, h1bc] at hbc
    · simp [Ordering.then, h1ab] at hab
    · simp [Ordering.then, h1ab] at hab
    · simp [Ordering.then, h1ab] at hab
  trans_lt_le a b c hab hbc := by
    cases h1ab : cmp1 a b <;> cases h1bc : cmp1 b c
    · have h1ac := h1.trans_lt_le a b c h1ab (by rw [h1bc]; decide)
      simp [Ordering.then, h1ac]
    · have h1ac := h1.trans_lt_le a b c h1ab (by rw [h1bc]; decide)
      simp [Ordering.then, h1ac]
    · simp [Ordering.then, h1bc] at hbc
    · have h1ac := h1.trans_le_lt a b c (by rw [h1ab]; decide) h1bc
      simp [Ordering.then, h1ac]
    · simp only [Ordering.then, h1ab, h1bc] at hab hbc
      have h1ac_le := h1.trans_le a b c (by rw [h1ab]; decide) (by rw [h1bc]; decide)
      cases h1ac : cmp1 a c
      · simp [Ordering.then]
      · simp only [Ordering.then]
        exact h2.trans_lt_le a b c hab hbc
      · exact absurd h1ac h1ac_le
    · simp [Ordering.then, h1bc] at hbc
    · simp [Ordering.then, h1ab] at hab
    · simp [Ordering.then, h1ab] at hab
    · simp [Ordering.then, h1ab] at hab
  trans_le_lt a b c hab hbc := by
    cases h1ab : cmp1 a b <;> cases h1bc : cmp1 b c
    · have h1ac := h1.trans_lt_le a b c h1ab (by rw [h1bc]; decide)
      simp [Ordering.then, h1ac]
    · have h1ac := h1.trans_lt_le a b c h1ab (by rw [h1bc]; decide)
      simp [Ordering.then, h1ac]
    · simp [Ordering.then, h1bc] at hbc
    · have h1ac := h1.trans_le_lt a b c (by rw [h1ab]; decide) h1bc
      simp [Ordering.then, h1ac]
    · simp only [Ordering.then, h1ab, h1bc] at hab hbc
      have h1ac_le := h1.trans_le a b c (by rw [h1ab]; decide) (by rw [h1bc]; decide)
      cases h1ac : cmp1 a c
      · simp [Ordering.then]
      · simp only [Ordering.then]
        exact h2.trans_le_lt a b c hab hbc
      · exact absurd h1ac h1ac_le
    · simp [Ordering.then, h1bc] at hbc
    · simp [Ordering.then, h1ab] at hab
    · simp [Ordering.then, h1ab] at hab
    · simp [Ordering.then, h1ab] at hab

private lemma isTotalOrderCmp_optionSomeFirst
    {cmp : α → α → Ordering}
    (h : IsTotalOrderCmp cmp) :
    IsTotalOrderCmp (compareOptionSomeFirst cmp) where
  swap a b := by
    cases a <;> cases b
    · rfl
    · rfl
    · rfl
    · exact h.swap _ _
  trans_le a b c hab hbc := by
    cases a <;> cases b <;> cases c <;> simp [compareOptionSomeFirst] at hab hbc ⊢
    exact h.trans_le _ _ _ hab hbc
  trans_lt_le a b c hab hbc := by
    cases a <;> cases b <;> cases c <;> simp [compareOptionSomeFirst] at hab hbc ⊢
    exact h.trans_lt_le _ _ _ hab hbc
  trans_le_lt a b c hab hbc := by
    cases a <;> cases b <;> cases c <;> simp [compareOptionSomeFirst] at hab hbc ⊢
    exact h.trans_le_lt _ _ _ hab hbc

private lemma isTotalOrderCmp_default
    (satisfies : Nat → CommuteConstraint → Bool)
    (constraints : List CommuteConstraint) :
    IsTotalOrderCmp (compareDefault satisfies constraints) :=
  isTotalOrderCmp_then
    (isTotalOrderCmp_comp isTotalOrderCmp_natDesc (fun (c : Candidate) => preferredMatchCount satisfies constraints c.locationId))
    (isTotalOrderCmp_comp isTotalOrderCmp_natDesc Candidate.transactionCount)

private lemma isTotalOrderCmp_lowestPrice : IsTotalOrderCmp compareLowestPrice := by
  have htuple : IsTotalOrderCmp (fun (p q : Nat × Nat × Nat) =>
      (compareNatAsc p.1 q.1).then ((compareNatAsc p.2.1 q.2.1).then (compareNatAsc p.2.2 q.2.2))) :=
    isTotalOrderCmp_then
      (isTotalOrderCmp_comp isTotalOrderCmp_natAsc Prod.fst)
      (isTotalOrderCmp_then
        (isTotalOrderCmp_comp isTotalOrderCmp_natAsc (fun (p : Nat × Nat × Nat) => p.2.1))
        (isTotalOrderCmp_comp isTotalOrderCmp_natAsc (fun (p : Nat × Nat × Nat) => p.2.2)))
  exact isTotalOrderCmp_comp htuple priceTuple

private lemma isTotalOrderCmp_commuteKey : IsTotalOrderCmp compareCommuteKey :=
  isTotalOrderCmp_optionSomeFirst
    (isTotalOrderCmp_then
      (isTotalOrderCmp_comp isTotalOrderCmp_natAsc Prod.fst)
      (isTotalOrderCmp_comp isTotalOrderCmp_natAsc Prod.snd))

private lemma isTotalOrderCmp_largestFloorSpace : IsTotalOrderCmp compareLargestFloorSpace :=
  isTotalOrderCmp_comp (isTotalOrderCmp_optionSomeFirst isTotalOrderCmp_natDesc) Candidate.latestFloorSpace

private lemma isTotalOrderCmp_candidates
    (criterion : SortCriterion)
    (satisfies : Nat → CommuteConstraint → Bool)
    (travelMinutes : Nat → CommuteConstraint → Option Nat)
    (constraints : List CommuteConstraint) :
    IsTotalOrderCmp (compareCandidates criterion satisfies travelMinutes constraints) := by
  cases criterion with
  | default =>
    exact isTotalOrderCmp_default satisfies constraints
  | shortestCommute destinationLabel =>
    exact isTotalOrderCmp_then
      (isTotalOrderCmp_comp isTotalOrderCmp_commuteKey
        (fun (c : Candidate) => commuteKey travelMinutes constraints destinationLabel c.locationId))
      (isTotalOrderCmp_default satisfies constraints)
  | lowestPrice =>
    exact isTotalOrderCmp_then isTotalOrderCmp_lowestPrice (isTotalOrderCmp_default satisfies constraints)
  | largestFloorSpace =>
    exact isTotalOrderCmp_then isTotalOrderCmp_largestFloorSpace (isTotalOrderCmp_default satisfies constraints)

private lemma insertBy_pairwise
    {le : α → α → Bool}
    (htotal : ∀ a b, le a b = true ∨ le b a = true)
    (htrans : ∀ a b c, le a b = true → le b c = true → le a c = true)
    (x : α) (ys : List α)
    (hys : List.Pairwise (fun a b => le a b = true) ys) :
    List.Pairwise (fun a b => le a b = true) (insertBy le x ys) := by
  induction ys with
  | nil =>
    simp [insertBy]
  | cons y ys ih =>
    rw [List.pairwise_cons] at hys
    rcases hys with ⟨hy, hys'⟩
    unfold insertBy
    split
    · rename_i hxy
      rw [List.pairwise_cons]
      refine ⟨?_, List.pairwise_cons.mpr ⟨hy, hys'⟩⟩
      intro z hz
      rw [List.mem_cons] at hz
      rcases hz with rfl | hz
      · exact hxy
      · exact htrans x y z hxy (hy z hz)
    · rename_i hnot
      have hyx : le y x = true := by
        rcases htotal x y with hxy | hyx
        · exact absurd hxy hnot
        · exact hyx
      rw [List.pairwise_cons]
      refine ⟨?_, ih hys'⟩
      intro z hz
      have hz' : z ∈ x :: ys := (insertBy_perm le x ys).mem_iff.mp hz
      rw [List.mem_cons] at hz'
      rcases hz' with rfl | hz'
      · exact hyx
      · exact hy z hz'

private lemma insertionSortBy_pairwise
    {le : α → α → Bool}
    (htotal : ∀ a b, le a b = true ∨ le b a = true)
    (htrans : ∀ a b c, le a b = true → le b c = true → le a c = true)
    (xs : List α) :
    List.Pairwise (fun a b => le a b = true) (insertionSortBy le xs) := by
  induction xs with
  | nil =>
    simp [insertionSortBy]
  | cons x xs ih =>
    exact insertBy_pairwise htotal htrans x (insertionSortBy le xs) ih

private lemma sortCandidates_pairwise_le
    (criterion : SortCriterion)
    (satisfies : Nat → CommuteConstraint → Bool)
    (travelMinutes : Nat → CommuteConstraint → Option Nat)
    (constraints : List CommuteConstraint)
    (candidates : List Candidate) :
    List.Pairwise
      (fun a b => compareCandidates criterion satisfies travelMinutes constraints a b ≠ .gt)
      (sortCandidates criterion satisfies travelMinutes constraints candidates) := by
  have hord := isTotalOrderCmp_candidates criterion satisfies travelMinutes constraints
  have htotal : ∀ a b,
      ((compareCandidates criterion satisfies travelMinutes constraints a b != .gt) = true) ∨
      ((compareCandidates criterion satisfies travelMinutes constraints b a != .gt) = true) := by
    intro a b
    have hs := hord.swap a b
    cases hab : compareCandidates criterion satisfies travelMinutes constraints a b
    · left; simp
    · left; simp
    · right
      rw [hab] at hs
      simp [Ordering.swap] at hs
      simp [← hs]
  have htrans : ∀ a b c,
      ((compareCandidates criterion satisfies travelMinutes constraints a b != .gt) = true) →
      ((compareCandidates criterion satisfies travelMinutes constraints b c != .gt) = true) →
      ((compareCandidates criterion satisfies travelMinutes constraints a c != .gt) = true) := by
    intro a b c hab hbc
    simp only [bne_iff_ne, ne_eq] at hab hbc ⊢
    exact hord.trans_le a b c hab hbc
  have hp := insertionSortBy_pairwise htotal htrans candidates
  exact hp.imp (by intro a b h; simpa [bne_iff_ne] using h)

theorem sortCandidates_shortestCommute_missingLast
    (destinationLabel : Option String)
    (satisfies : Nat → CommuteConstraint → Bool)
    (travelMinutes : Nat → CommuteConstraint → Option Nat)
    (constraints : List CommuteConstraint)
    (candidates : List Candidate) :
    List.Pairwise
      (fun a b =>
        commuteKey travelMinutes constraints destinationLabel a.locationId = none →
        commuteKey travelMinutes constraints destinationLabel b.locationId = none)
      (sortCandidates (.shortestCommute destinationLabel) satisfies travelMinutes constraints candidates) := by
  have hp := sortCandidates_pairwise_le (.shortestCommute destinationLabel) satisfies travelMinutes constraints candidates
  refine hp.imp ?_
  intro a b hle ha
  cases hb : commuteKey travelMinutes constraints destinationLabel b.locationId with
  | none => rfl
  | some k =>
    exfalso
    apply hle
    simp [compareCandidates, compareCommuteKey, compareOptionSomeFirst, ha, hb, Ordering.then]

theorem sortCandidates_largestFloorSpace_missingLast
    (satisfies : Nat → CommuteConstraint → Bool)
    (travelMinutes : Nat → CommuteConstraint → Option Nat)
    (constraints : List CommuteConstraint)
    (candidates : List Candidate) :
    List.Pairwise
      (fun a b => a.latestFloorSpace = none → b.latestFloorSpace = none)
      (sortCandidates .largestFloorSpace satisfies travelMinutes constraints candidates) := by
  have hp := sortCandidates_pairwise_le .largestFloorSpace satisfies travelMinutes constraints candidates
  refine hp.imp ?_
  intro a b hle ha
  cases hb : b.latestFloorSpace with
  | none => rfl
  | some k =>
    exfalso
    apply hle
    simp [compareCandidates, compareLargestFloorSpace, compareOptionSomeFirst, ha, hb, Ordering.then]

theorem sortCandidates_lowestPrice_dealOrder
    (satisfies : Nat → CommuteConstraint → Bool)
    (travelMinutes : Nat → CommuteConstraint → Option Nat)
    (constraints : List CommuteConstraint)
    (candidates : List Candidate) :
    List.Pairwise
      (fun a b =>
        (a.deal = .jeonse → b.deal ≠ .wolse) ∧
        (a.deal = .sale → b.deal = .sale))
      (sortCandidates .lowestPrice satisfies travelMinutes constraints candidates) := by
  have hp := sortCandidates_pairwise_le .lowestPrice satisfies travelMinutes constraints candidates
  refine hp.imp ?_
  intro a b hle
  constructor
  · intro ha hb
    apply hle
    simp [compareCandidates, compareLowestPrice, priceTuple, ha, hb, compareNatAsc, Ordering.then]
  · intro ha
    cases hb : b.deal with
    | sale => rfl
    | wolse =>
      exfalso
      apply hle
      simp [compareCandidates, compareLowestPrice, priceTuple, ha, hb, compareNatAsc, Ordering.then]
    | jeonse =>
      exfalso
      apply hle
      simp [compareCandidates, compareLowestPrice, priceTuple, ha, hb, compareNatAsc, Ordering.then]

theorem sortCandidates_shortestCommute_noConstraints_matchesDefault
    (destinationLabel : Option String)
    (satisfies : Nat → CommuteConstraint → Bool)
    (travelMinutes : Nat → CommuteConstraint → Option Nat)
    (candidates : List Candidate) :
    sortCandidates (.shortestCommute destinationLabel) satisfies travelMinutes [] candidates =
      sortCandidates .default satisfies travelMinutes [] candidates := by
  have hkey : ∀ loc, commuteKey travelMinutes [] destinationLabel loc = none := by
    intro loc
    cases destinationLabel <;>
      simp [commuteKey, activeCommuteConstraints, defaultActiveConstraints, aggregateTravelTimes]
  simp [sortCandidates, compareCandidates, hkey, compareCommuteKey, compareOptionSomeFirst, Ordering.then]
