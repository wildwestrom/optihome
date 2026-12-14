import Spec.Lemma
import Spec.Housing

/-- Floor area in the configured display unit (currently square meters, swappable to pyeong). -/
abbrev FloorSpace := Nat

/-- Maximum spending limits for housing search, expressed in manwon (10,000 KRW). -/
structure Budget where
  /-- Maximum purchase price in manwon for outright sale listings, if capped. -/
  maxSale : Option Nat
  /-- Maximum deposit in manwon for jeonse and wolse listings, if capped. -/
  maxDeposit : Option Nat
  /-- Maximum monthly rent in manwon for wolse listings, if capped. -/
  maxMonthlyRent : Option Nat
  deriving BEq, DecidableEq, Repr

/-- A single live residential listing from Naver Land (`fin.land.naver.com`). -/
structure Listing where
  /-- The residential building category of the listed property. -/
  housingType : HousingType
  /-- Whether the listing is a sale, jeonse, or wolse. -/
  deal : Deal
  /-- Sale price or lease deposit in manwon. -/
  amountManwon : Nat
  /-- Monthly rent in manwon (zero for sale and jeonse). -/
  monthlyRentManwon : Nat
  /-- Exclusive floor space in the configured unit, when recorded. -/
  floorSpace : Option FloorSpace
  /-- Identifier of the building, complex, or location. -/
  locationId : Nat
  /-- Lease duration in whole months, when explicitly stated on the listing. Absent (`none`) for sales or listings without a stated lease duration. -/
  leaseMonths : Option Nat := none
  /-- Median scaled monthly housing cost of peer live listings in the same complex, housing type, deal type, and floor-area band when at least three peers exist. Computed opportunistically and absent (`none`) when fewer than three peers exist or for sales. -/
  peerMedianEffective240 : Option Nat := none
  deriving BEq, DecidableEq, Repr

/-- Classifies a live Naver Land listing as a normal long-term lease or a short-term rental. For `sale` and `jeonse`, always returns `standard`. For `wolse`, when `leaseMonths` is recorded, returns `shortTerm` if `months < 11` and `standard` otherwise. When `leaseMonths` is absent, falls back to `hasShortTermKeyword` (a stand-in for the shell's listing-text detector) or a low-deposit ratio (`monthlyRentManwon > 0` and `amountManwon ≤ 3 * monthlyRentManwon`). Recorded `leaseMonths` takes precedence over the ratio and keyword fallback so standard long-term leases with low deposits are not misclassified. -/
def classifyLeaseTerm
    (deal : Deal)
    (amountManwon monthlyRentManwon : Nat)
    (leaseMonths : Option Nat)
    (hasShortTermKeyword : Bool := false) : LeaseTerm :=
  match deal with
  | .sale => .standard
  | .jeonse => .standard
  | .wolse =>
    match leaseMonths with
    | some months =>
      if months < 11 then .shortTerm else .standard
    | none =>
      if hasShortTermKeyword = true ∨ (monthlyRentManwon > 0 ∧ amountManwon ≤ 3 * monthlyRentManwon) then
        .shortTerm
      else
        .standard

theorem classifyLeaseTerm_sale_isStandard
    (amountManwon monthlyRentManwon : Nat)
    (leaseMonths : Option Nat)
    (hasShortTermKeyword : Bool) :
    classifyLeaseTerm .sale amountManwon monthlyRentManwon leaseMonths hasShortTermKeyword = .standard :=
  rfl

theorem classifyLeaseTerm_jeonse_isStandard
    (amountManwon monthlyRentManwon : Nat)
    (leaseMonths : Option Nat)
    (hasShortTermKeyword : Bool) :
    classifyLeaseTerm .jeonse amountManwon monthlyRentManwon leaseMonths hasShortTermKeyword = .standard :=
  rfl

theorem classifyLeaseTerm_wolse_shortLeaseMonths_isShortTerm
    (amountManwon monthlyRentManwon months : Nat)
    (hasShortTermKeyword : Bool)
    (hshort : months < 11) :
    classifyLeaseTerm .wolse amountManwon monthlyRentManwon (some months) hasShortTermKeyword = .shortTerm := by
  simp [classifyLeaseTerm, hshort]

theorem classifyLeaseTerm_wolse_standardLeaseMonths_isStandard
    (amountManwon monthlyRentManwon months : Nat)
    (hasShortTermKeyword : Bool)
    (hstd : months ≥ 11) :
    classifyLeaseTerm .wolse amountManwon monthlyRentManwon (some months) hasShortTermKeyword = .standard := by
  simp [classifyLeaseTerm, Nat.not_lt.mpr hstd]

theorem classifyLeaseTerm_wolse_missingMonths_lowDepositRatio_isShortTerm
    (amountManwon monthlyRentManwon : Nat)
    (hasShortTermKeyword : Bool)
    (hrent : monthlyRentManwon > 0)
    (hratio : amountManwon ≤ 3 * monthlyRentManwon) :
    classifyLeaseTerm .wolse amountManwon monthlyRentManwon none hasShortTermKeyword = .shortTerm := by
  simp [classifyLeaseTerm, hrent, hratio]

theorem classifyLeaseTerm_wolse_missingMonths_keyword_isShortTerm
    (amountManwon monthlyRentManwon : Nat) :
    classifyLeaseTerm .wolse amountManwon monthlyRentManwon none true = .shortTerm := by
  simp [classifyLeaseTerm]

theorem classifyLeaseTerm_wolse_missingMonths_standardFallback_isStandard
    (amountManwon monthlyRentManwon : Nat)
    (hnotLow : monthlyRentManwon = 0 ∨ amountManwon > 3 * monthlyRentManwon) :
    classifyLeaseTerm .wolse amountManwon monthlyRentManwon none false = .standard := by
  unfold classifyLeaseTerm
  rcases hnotLow with hzero | hgt
  · simp [hzero]
  · simp [Nat.not_le.mpr hgt]

example : classifyLeaseTerm .wolse 500 290 (some 3) false = .shortTerm := by decide
example : classifyLeaseTerm .wolse 250 250 none false = .shortTerm := by decide
example : classifyLeaseTerm .wolse 100 100 (some 11) false = .standard := by decide
example : classifyLeaseTerm .wolse 2000 150 none false = .standard := by decide

/-- Computes a scaled monthly rental cost in exact integer arithmetic using a five-percent annual deposit-to-rent conversion rate. Multiplying `deposit * 5 / (100 * 12) + monthlyRent` by `240` yields `amountManwon + 240 * monthlyRentManwon`, avoiding floating-point rounding and reducing cleanly to `amountManwon` for `jeonse` where `monthlyRentManwon = 0`. -/
def effectiveMonthlyCost240 (amountManwon monthlyRentManwon : Nat) : Nat :=
  amountManwon + 240 * monthlyRentManwon

/-- Classifies a live Naver Land listing as a whole-unit dwelling or a partial-unit rental. Outright sales (`sale`) are always `wholeUnit` because purchasing a split-unit apartment transfers the entire legal dwelling. For rentals (`jeonse` and `wolse`), returns `partialUnit` if `hasPartialUnitKeyword` is `true` (stand-in for the shell's live-listing text detector) or if `peerMedianEffective240` (computed opportunistically from same-complex live listings when at least three peers exist, and `none` otherwise) is recorded and the scaled cost is strictly below half of the peer median (`2 * effectiveMonthlyCost240 < med`); otherwise returns `wholeUnit`. -/
def classifyUnitScope
    (deal : Deal)
    (amountManwon monthlyRentManwon : Nat)
    (peerMedianEffective240 : Option Nat)
    (hasPartialUnitKeyword : Bool := false) : UnitScope :=
  match deal with
  | .sale => .wholeUnit
  | .jeonse | .wolse =>
    if hasPartialUnitKeyword = true then
      .partialUnit
    else
      match peerMedianEffective240 with
      | some med =>
        if 2 * effectiveMonthlyCost240 amountManwon monthlyRentManwon < med then
          .partialUnit
        else
          .wholeUnit
      | none => .wholeUnit

theorem classifyUnitScope_sale_isWholeUnit
    (amountManwon monthlyRentManwon : Nat)
    (peerMedianEffective240 : Option Nat)
    (hasPartialUnitKeyword : Bool) :
    classifyUnitScope .sale amountManwon monthlyRentManwon peerMedianEffective240 hasPartialUnitKeyword = .wholeUnit :=
  rfl

theorem classifyUnitScope_rental_keyword_isPartialUnit
    (deal : Deal)
    (hrental : deal ≠ .sale)
    (amountManwon monthlyRentManwon : Nat)
    (peerMedianEffective240 : Option Nat) :
    classifyUnitScope deal amountManwon monthlyRentManwon peerMedianEffective240 true = .partialUnit := by
  cases deal with
  | sale => exact absurd rfl hrental
  | jeonse => rfl
  | wolse => rfl

theorem classifyUnitScope_rental_belowHalfPeerMedian_isPartialUnit
    (deal : Deal)
    (hrental : deal ≠ .sale)
    (amountManwon monthlyRentManwon med : Nat)
    (hlow : 2 * effectiveMonthlyCost240 amountManwon monthlyRentManwon < med) :
    classifyUnitScope deal amountManwon monthlyRentManwon (some med) false = .partialUnit := by
  cases deal with
  | sale => exact absurd rfl hrental
  | jeonse => simp [classifyUnitScope, hlow]
  | wolse => simp [classifyUnitScope, hlow]

theorem classifyUnitScope_rental_atLeastHalfPeerMedian_isWholeUnit
    (deal : Deal)
    (hrental : deal ≠ .sale)
    (amountManwon monthlyRentManwon med : Nat)
    (hok : med ≤ 2 * effectiveMonthlyCost240 amountManwon monthlyRentManwon) :
    classifyUnitScope deal amountManwon monthlyRentManwon (some med) false = .wholeUnit := by
  cases deal with
  | sale => exact absurd rfl hrental
  | jeonse => simp [classifyUnitScope, Nat.not_lt.mpr hok]
  | wolse => simp [classifyUnitScope, Nat.not_lt.mpr hok]

theorem classifyUnitScope_rental_missingPeerMedian_isWholeUnit
    (deal : Deal)
    (hrental : deal ≠ .sale)
    (amountManwon monthlyRentManwon : Nat) :
    classifyUnitScope deal amountManwon monthlyRentManwon none false = .wholeUnit := by
  cases deal with
  | sale => exact absurd rfl hrental
  | jeonse => rfl
  | wolse => rfl

example : classifyUnitScope .wolse 1000 163 (some 216000) false = .partialUnit := by decide
example : classifyUnitScope .jeonse 30000 0 (some 120000) false = .partialUnit := by decide
example : classifyUnitScope .sale 175000 0 none true = .wholeUnit := by decide
example : classifyUnitScope .wolse 50000 150 (some 100000) false = .wholeUnit := by decide

/-- Checks whether a live Naver Land listing is affordable under a budget; omitted caps impose no limit for that component. -/
def Budget.matches (budget : Budget) (listing : Listing) : Bool :=
  match listing.deal with
  | .sale =>
    match budget.maxSale with
    | some cap => listing.amountManwon ≤ cap
    | none => true
  | .jeonse =>
    match budget.maxDeposit with
    | some cap => listing.amountManwon ≤ cap
    | none => true
  | .wolse =>
    let depositOk :=
      match budget.maxDeposit with
      | some dep => listing.amountManwon ≤ dep
      | none => true
    let rentOk :=
      match budget.maxMonthlyRent with
      | some rent => listing.monthlyRentManwon ≤ rent
      | none => true
    depositOk && rentOk
