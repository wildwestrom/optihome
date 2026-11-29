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
     , transactionCount := 1 }]
  | c :: cs =>
    if c.locationId == tx.locationId && c.housingType == tx.housingType && c.deal == tx.deal then
      { c with transactionCount := c.transactionCount + 1 } :: cs
    else
      c :: insertTransaction tx cs

private def groupTransactions : List Transaction → List Candidate
  | [] => []
  | tx :: txs => insertTransaction tx (groupTransactions txs)

/-- Filters transactions first by optional active housing types and deals (`none` allows all; `some []` matches none), budget, and optional minimum floor space (excluding records with missing floor space when a minimum is set), then groups surviving transactions by `(locationId, housingType, deal)` into candidates. -/
def Candidate.fromTransactions
    (housingTypes : Option (List HousingType))
    (deals : Option (List Deal))
    (budget : Budget)
    (minFloorSpace : Option FloorSpace)
    (transactions : List Transaction) : List Candidate :=
  let surviving := transactions.filter fun tx =>
    matchesOptionalList housingTypes tx.housingType &&
    matchesOptionalList deals tx.deal &&
    budget.matches tx &&
    matchesMinFloorSpace minFloorSpace tx.floorSpace
  groupTransactions surviving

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
    (transactions : List Transaction) :
    ∀ c ∈ Candidate.fromTransactions housingTypes deals budget minFloorSpace transactions,
      c.transactionCount ≥ 1 :=
  groupTransactions_transactionCount_atLeastOne _

theorem Candidate.fromTransactions_everyCandidate_isAffordable
    (housingTypes : Option (List HousingType))
    (deals : Option (List Deal))
    (budget : Budget)
    (minFloorSpace : Option FloorSpace)
    (transactions : List Transaction) :
    ∀ c ∈ Candidate.fromTransactions housingTypes deals budget minFloorSpace transactions,
      ∃ tx ∈ transactions,
        tx.locationId = c.locationId ∧
        tx.housingType = c.housingType ∧
        tx.deal = c.deal ∧
        (∀ hs, housingTypes = some hs → hs.contains tx.housingType = true) ∧
        (∀ ds, deals = some ds → ds.contains tx.deal = true) ∧
        budget.matches tx = true ∧
        (∀ m, minFloorSpace = some m → ∃ a, tx.floorSpace = some a ∧ m ≤ a) := by
  sorry

theorem Candidate.fromTransactions_noDuplicateKeys
    (housingTypes : Option (List HousingType))
    (deals : Option (List Deal))
    (budget : Budget)
    (minFloorSpace : Option FloorSpace)
    (transactions : List Transaction) :
    List.Pairwise
      (fun a b => (a.locationId, a.housingType, a.deal) ≠ (b.locationId, b.housingType, b.deal))
      (Candidate.fromTransactions housingTypes deals budget minFloorSpace transactions) := by
  sorry

theorem Candidate.fromTransactions_emptyHousingTypes_isEmpty
    (deals : Option (List Deal))
    (budget : Budget)
    (minFloorSpace : Option FloorSpace)
    (transactions : List Transaction) :
    Candidate.fromTransactions (some []) deals budget minFloorSpace transactions = [] := by
  have h : transactions.filter (fun _ => false) = [] := by simp [List.filter_eq_nil_iff]
  simp [Candidate.fromTransactions, matchesOptionalList, h, groupTransactions]

theorem Candidate.fromTransactions_emptyDeals_isEmpty
    (housingTypes : Option (List HousingType))
    (budget : Budget)
    (minFloorSpace : Option FloorSpace)
    (transactions : List Transaction) :
    Candidate.fromTransactions housingTypes (some []) budget minFloorSpace transactions = [] := by
  have h : transactions.filter (fun _ => false) = [] := by simp [List.filter_eq_nil_iff]
  simp [Candidate.fromTransactions, matchesOptionalList, h, groupTransactions]
