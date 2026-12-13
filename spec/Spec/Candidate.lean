import Spec.Lemma
import Spec.Housing
import Spec.Budget

/-- A deduplicated geocoded location for a single `(locationId, housingType, deal)` aggregated from its surviving affordable transactions. -/
structure Candidate where
  /-- Identifier of the geocoded building or location. -/
  locationId : Nat
  /-- The single housing type represented by this candidate. -/
  housingType : HousingType
  /-- The single deal type represented by this candidate. -/
  deal : Deal
  /-- Geocoding accuracy of this candidate's location; functionally determined by `locationId`, and all geocoded precisions are included by default. -/
  precision : Precision
  /-- Number of matching affordable transactions grouped into this candidate (at least 1). -/
  transactionCount : Nat
  /-- Representative sale price or lease deposit in manwon from the most recent surviving transaction. -/
  latestAmountManwon : Nat
  /-- Representative monthly rent in manwon from the most recent surviving transaction. -/
  latestMonthlyRentManwon : Nat
  /-- Representative exclusive floor space from the most recent surviving transaction, when recorded. -/
  latestFloorSpace : Option FloorSpace
  /-- Contract date of the most recent surviving transaction used for representative fields. -/
  latestContractDate : Nat
  deriving BEq, DecidableEq, Repr

private def matchesOptionalList [BEq α] (allowed : Option (List α)) (x : α) : Bool :=
  match allowed with
  | none => true
  | some xs => xs.contains x

private def matchesMinFloorSpace (minFloorSpace : Option FloorSpace) (floorSpace : Option FloorSpace) : Bool :=
  match minFloorSpace with
  | none => true
  | some minA =>
    match floorSpace with
    | some a => minA ≤ a
    | none => false

private def insertTransaction (tx : Transaction) : List Candidate → List Candidate
  | [] =>
    [{ locationId := tx.locationId
     , housingType := tx.housingType
     , deal := tx.deal
     , precision := tx.precision
     , transactionCount := 1
     , latestAmountManwon := tx.amountManwon
     , latestMonthlyRentManwon := tx.monthlyRentManwon
     , latestFloorSpace := tx.floorSpace
     , latestContractDate := tx.contractDate }]
  | c :: cs =>
    if c.locationId == tx.locationId && c.housingType == tx.housingType && c.deal == tx.deal then
      let isNewer := tx.contractDate ≥ c.latestContractDate
      { c with
        transactionCount := c.transactionCount + 1
      , latestAmountManwon := if isNewer then tx.amountManwon else c.latestAmountManwon
      , latestMonthlyRentManwon := if isNewer then tx.monthlyRentManwon else c.latestMonthlyRentManwon
      , latestFloorSpace := if isNewer then tx.floorSpace else c.latestFloorSpace
      , latestContractDate := if isNewer then tx.contractDate else c.latestContractDate } :: cs
    else
      c :: insertTransaction tx cs

private def groupTransactions : List Transaction → List Candidate
  | [] => []
  | tx :: txs => insertTransaction tx (groupTransactions txs)

/-- Filters transactions by active housing types and deals, budget, optional minimum floor space, lease term, and unit scope, then groups surviving transactions into deduplicated candidates. Optional active lists allow all values when `none` and match none when `some []`; missing floor space is excluded when a minimum is set; short-term rentals are excluded unless `includeShortTerm` is `true`; partial-unit rentals are excluded unless `includePartialUnit` is `true`. -/
def Candidate.fromTransactions
    (housingTypes : Option (List HousingType))
    (deals : Option (List Deal))
    (budget : Budget)
    (minFloorSpace : Option FloorSpace)
    (includeShortTerm : Bool := false)
    (includePartialUnit : Bool := false)
    (transactions : List Transaction) : List Candidate :=
  let surviving := transactions.filter fun tx =>
    matchesOptionalList housingTypes tx.housingType &&
    matchesOptionalList deals tx.deal &&
    budget.matches tx &&
    matchesMinFloorSpace minFloorSpace tx.floorSpace &&
    (includeShortTerm || classifyLeaseTerm tx.deal tx.amountManwon tx.monthlyRentManwon tx.leaseMonths false == .standard) &&
    (includePartialUnit || classifyUnitScope tx.deal tx.amountManwon tx.monthlyRentManwon tx.peerMedianEffective240 false == .wholeUnit)
  groupTransactions surviving

theorem Candidate.fromTransactions_excludesShortTermByDefault
    (housingTypes : Option (List HousingType))
    (deals : Option (List Deal))
    (budget : Budget)
    (minFloorSpace : Option FloorSpace)
    (includePartialUnit : Bool := false)
    (transactions : List Transaction)
    (hallShort : ∀ tx ∈ transactions,
      classifyLeaseTerm tx.deal tx.amountManwon tx.monthlyRentManwon tx.leaseMonths false = .shortTerm) :
    Candidate.fromTransactions housingTypes deals budget minFloorSpace false includePartialUnit transactions = [] := by
  unfold Candidate.fromTransactions
  have hnil : transactions.filter (fun tx =>
      matchesOptionalList housingTypes tx.housingType &&
      matchesOptionalList deals tx.deal &&
      budget.matches tx &&
      matchesMinFloorSpace minFloorSpace tx.floorSpace &&
      (false || classifyLeaseTerm tx.deal tx.amountManwon tx.monthlyRentManwon tx.leaseMonths false == .standard) &&
      (includePartialUnit || classifyUnitScope tx.deal tx.amountManwon tx.monthlyRentManwon tx.peerMedianEffective240 false == .wholeUnit)) = [] := by
    rw [List.filter_eq_nil_iff]
    intro tx htx
    simp only [Bool.false_or, hallShort tx htx]
    have hneq : (LeaseTerm.shortTerm == LeaseTerm.standard) = false := by decide
    simp [hneq]
  rw [hnil]
  rfl

theorem Candidate.fromTransactions_excludesPartialUnitByDefault
    (housingTypes : Option (List HousingType))
    (deals : Option (List Deal))
    (budget : Budget)
    (minFloorSpace : Option FloorSpace)
    (includeShortTerm : Bool := false)
    (transactions : List Transaction)
    (hallPartial : ∀ tx ∈ transactions,
      classifyUnitScope tx.deal tx.amountManwon tx.monthlyRentManwon tx.peerMedianEffective240 false = .partialUnit) :
    Candidate.fromTransactions housingTypes deals budget minFloorSpace includeShortTerm false transactions = [] := by
  unfold Candidate.fromTransactions
  have hnil : transactions.filter (fun tx =>
      matchesOptionalList housingTypes tx.housingType &&
      matchesOptionalList deals tx.deal &&
      budget.matches tx &&
      matchesMinFloorSpace minFloorSpace tx.floorSpace &&
      (includeShortTerm || classifyLeaseTerm tx.deal tx.amountManwon tx.monthlyRentManwon tx.leaseMonths false == .standard) &&
      (false || classifyUnitScope tx.deal tx.amountManwon tx.monthlyRentManwon tx.peerMedianEffective240 false == .wholeUnit)) = [] := by
    rw [List.filter_eq_nil_iff]
    intro tx htx
    simp only [Bool.false_or, hallPartial tx htx]
    have hneq : (UnitScope.partialUnit == UnitScope.wholeUnit) = false := by decide
    simp [hneq]
  rw [hnil]
  rfl

private lemma insertTransaction_transactionCount_atLeastOne
    (tx : Transaction) (cs : List Candidate)
    (hcs : ∀ c ∈ cs, c.transactionCount ≥ 1) :
    ∀ c ∈ insertTransaction tx cs, c.transactionCount ≥ 1 := by
  induction cs with
  | nil =>
    simp [insertTransaction]
  | cons hd tl ih =>
    intro c hc
    simp only [insertTransaction] at hc
    split at hc
    · simp only [List.mem_cons] at hc
      rcases hc with rfl | htl
      · dsimp
        omega
      · exact hcs c (List.mem_cons_of_mem _ htl)
    · simp only [List.mem_cons] at hc
      rcases hc with rfl | htl
      · exact hcs c List.mem_cons_self
      · exact ih (fun x hx => hcs x (List.mem_cons_of_mem _ hx)) c htl

private lemma groupTransactions_transactionCount_atLeastOne
    (txs : List Transaction) :
    ∀ c ∈ groupTransactions txs, c.transactionCount ≥ 1 := by
  induction txs with
  | nil =>
    simp [groupTransactions]
  | cons tx txs ih =>
    exact insertTransaction_transactionCount_atLeastOne tx (groupTransactions txs) ih

theorem Candidate.fromTransactions_transactionCount_atLeastOne
    (housingTypes : Option (List HousingType))
    (deals : Option (List Deal))
    (budget : Budget)
    (minFloorSpace : Option FloorSpace)
    (includeShortTerm : Bool := false)
    (includePartialUnit : Bool := false)
    (transactions : List Transaction) :
    ∀ c ∈ Candidate.fromTransactions housingTypes deals budget minFloorSpace includeShortTerm includePartialUnit transactions,
      c.transactionCount ≥ 1 :=
  groupTransactions_transactionCount_atLeastOne _

private lemma insertTransaction_mem_key
    (tx : Transaction) (cs : List Candidate) (c : Candidate)
    (hc : c ∈ insertTransaction tx cs) :
    (tx.locationId = c.locationId ∧ tx.housingType = c.housingType ∧ tx.deal = c.deal) ∨
    ∃ c' ∈ cs, c'.locationId = c.locationId ∧ c'.housingType = c.housingType ∧ c'.deal = c.deal := by
  induction cs with
  | nil =>
    simp only [insertTransaction, List.mem_singleton] at hc
    subst hc
    exact Or.inl ⟨rfl, rfl, rfl⟩
  | cons hd tl ih =>
    simp only [insertTransaction] at hc
    split at hc
    · simp only [List.mem_cons] at hc
      rcases hc with rfl | htl
      · exact Or.inr ⟨hd, List.mem_cons_self, rfl, rfl, rfl⟩
      · exact Or.inr ⟨c, List.mem_cons_of_mem _ htl, rfl, rfl, rfl⟩
    · simp only [List.mem_cons] at hc
      rcases hc with rfl | htl
      · exact Or.inr ⟨c, List.mem_cons_self, rfl, rfl, rfl⟩
      · rcases ih htl with htx | ⟨c', hc', hkey⟩
        · exact Or.inl htx
        · exact Or.inr ⟨c', List.mem_cons_of_mem _ hc', hkey⟩

private lemma groupTransactions_mem_exists_tx
    (txs : List Transaction) :
    ∀ c ∈ groupTransactions txs,
      ∃ tx ∈ txs,
        tx.locationId = c.locationId ∧
        tx.housingType = c.housingType ∧
        tx.deal = c.deal := by
  induction txs with
  | nil =>
    simp [groupTransactions]
  | cons tx txs ih =>
    intro c hc
    rcases insertTransaction_mem_key tx (groupTransactions txs) c hc with htx | ⟨c', hc', hloc, htype, hdeal⟩
    · exact ⟨tx, List.mem_cons_self, htx⟩
    · rcases ih c' hc' with ⟨tx', htx', hloc', htype', hdeal'⟩
      exact ⟨tx', List.mem_cons_of_mem _ htx', hloc'.trans hloc, htype'.trans htype, hdeal'.trans hdeal⟩

theorem Candidate.fromTransactions_everyCandidate_isAffordable
    (housingTypes : Option (List HousingType))
    (deals : Option (List Deal))
    (budget : Budget)
    (minFloorSpace : Option FloorSpace)
    (includeShortTerm : Bool := false)
    (includePartialUnit : Bool := false)
    (transactions : List Transaction) :
    ∀ c ∈ Candidate.fromTransactions housingTypes deals budget minFloorSpace includeShortTerm includePartialUnit transactions,
      ∃ tx ∈ transactions,
        tx.locationId = c.locationId ∧
        tx.housingType = c.housingType ∧
        tx.deal = c.deal ∧
        (∀ hs, housingTypes = some hs → hs.contains tx.housingType = true) ∧
        (∀ ds, deals = some ds → ds.contains tx.deal = true) ∧
        budget.matches tx = true ∧
        (∀ m, minFloorSpace = some m → ∃ a, tx.floorSpace = some a ∧ m ≤ a) := by
  intro c hc
  rcases groupTransactions_mem_exists_tx _ c hc with ⟨tx, htx, hloc, htype, hdeal⟩
  rw [List.mem_filter] at htx
  rcases htx with ⟨htxMem, hpred⟩
  simp only [Bool.and_eq_true] at hpred
  rcases hpred with ⟨⟨⟨⟨⟨hHousing, hDeal⟩, hBudget⟩, hFloor⟩, _⟩, _⟩
  refine ⟨tx, htxMem, hloc, htype, hdeal, ?_, ?_, hBudget, ?_⟩
  · intro hs hEq
    subst hEq
    simpa [matchesOptionalList] using hHousing
  · intro ds hEq
    subst hEq
    simpa [matchesOptionalList] using hDeal
  · intro m hEq
    subst hEq
    cases hfs : tx.floorSpace with
    | none =>
      simp [matchesMinFloorSpace, hfs] at hFloor
    | some a =>
      refine ⟨a, rfl, ?_⟩
      simpa [matchesMinFloorSpace, hfs] using hFloor

private lemma insertTransaction_noDuplicateKeys
    (tx : Transaction) (cs : List Candidate)
    (hcs : List.Pairwise
      (fun a b => (a.locationId, a.housingType, a.deal) ≠ (b.locationId, b.housingType, b.deal))
      cs) :
    List.Pairwise
      (fun a b => (a.locationId, a.housingType, a.deal) ≠ (b.locationId, b.housingType, b.deal))
      (insertTransaction tx cs) := by
  induction cs with
  | nil =>
    simp [insertTransaction]
  | cons hd tl ih =>
    rw [List.pairwise_cons] at hcs
    rcases hcs with ⟨hhd, htl⟩
    simp only [insertTransaction]
    split
    · rw [List.pairwise_cons]
      exact ⟨hhd, htl⟩
    · rename_i hne
      rw [List.pairwise_cons]
      refine ⟨?_, ih htl⟩
      intro c hc
      rcases insertTransaction_mem_key tx tl c hc with ⟨hloc, htype, hdeal⟩ | ⟨c', hc', hloc, htype, hdeal⟩
      · intro heq
        simp only [Prod.mk.injEq] at heq
        rcases heq with ⟨heqLoc, heqType, heqDeal⟩
        have hlocEq : hd.locationId = tx.locationId := heqLoc.trans hloc.symm
        have htypeEq : hd.housingType = tx.housingType := heqType.trans htype.symm
        have hdealEq : hd.deal = tx.deal := heqDeal.trans hdeal.symm
        apply hne
        rw [hlocEq, htypeEq, hdealEq]
        simp only [Bool.and_eq_true, beq_self_eq_true, true_and]
        cases tx.housingType <;> cases tx.deal <;> decide
      · intro heq
        apply hhd c' hc'
        simp only [Prod.mk.injEq] at heq ⊢
        exact ⟨heq.1.trans hloc.symm, heq.2.1.trans htype.symm, heq.2.2.trans hdeal.symm⟩

private lemma groupTransactions_noDuplicateKeys
    (txs : List Transaction) :
    List.Pairwise
      (fun a b => (a.locationId, a.housingType, a.deal) ≠ (b.locationId, b.housingType, b.deal))
      (groupTransactions txs) := by
  induction txs with
  | nil =>
    simp [groupTransactions]
  | cons tx txs ih =>
    exact insertTransaction_noDuplicateKeys tx (groupTransactions txs) ih

theorem Candidate.fromTransactions_noDuplicateKeys
    (housingTypes : Option (List HousingType))
    (deals : Option (List Deal))
    (budget : Budget)
    (minFloorSpace : Option FloorSpace)
    (includeShortTerm : Bool := false)
    (includePartialUnit : Bool := false)
    (transactions : List Transaction) :
    List.Pairwise
      (fun a b => (a.locationId, a.housingType, a.deal) ≠ (b.locationId, b.housingType, b.deal))
      (Candidate.fromTransactions housingTypes deals budget minFloorSpace includeShortTerm includePartialUnit transactions) :=
  groupTransactions_noDuplicateKeys _

theorem Candidate.fromTransactions_emptyHousingTypes_isEmpty
    (deals : Option (List Deal))
    (budget : Budget)
    (minFloorSpace : Option FloorSpace)
    (includeShortTerm : Bool := false)
    (includePartialUnit : Bool := false)
    (transactions : List Transaction) :
    Candidate.fromTransactions (some []) deals budget minFloorSpace includeShortTerm includePartialUnit transactions = [] := by
  have h : transactions.filter (fun _ => false) = [] := by simp [List.filter_eq_nil_iff]
  simp [Candidate.fromTransactions, matchesOptionalList, h, groupTransactions]

theorem Candidate.fromTransactions_emptyDeals_isEmpty
    (housingTypes : Option (List HousingType))
    (budget : Budget)
    (minFloorSpace : Option FloorSpace)
    (includeShortTerm : Bool := false)
    (includePartialUnit : Bool := false)
    (transactions : List Transaction) :
    Candidate.fromTransactions housingTypes (some []) budget minFloorSpace includeShortTerm includePartialUnit transactions = [] := by
  have h : transactions.filter (fun _ => false) = [] := by simp [List.filter_eq_nil_iff]
  simp [Candidate.fromTransactions, matchesOptionalList, h, groupTransactions]
