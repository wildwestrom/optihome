import Spec.Lemma
import Spec.Housing
import Spec.Budget

/-- The vertical placement category of a residential unit within its building. -/
inductive FloorKind where
  /-- A regular above-ground residential floor. -/
  | standard
  /-- A basement or semi-basement unit (지하/반지하). -/
  | basement
  /-- A rooftop dwelling unit (옥탑방). -/
  | rooftop
  deriving BEq, DecidableEq, Repr

/-- A listing warning flag indicating a common Korean housing trap. -/
inductive Trap where
  /-- A short-term rental disguised among regular lease listings. -/
  | shortTerm
  /-- A partial-unit rental such as a split-unit studio or sharehouse room. -/
  | partialUnit
  /-- A basement, semi-basement, or rooftop unit. -/
  | substandardFloor
  /-- A rental with an unusually high monthly maintenance fee. -/
  | highMaintenanceFee
  deriving BEq, DecidableEq, Repr

/-- Checks whether a floor placement is a substandard living space such as a basement or rooftop unit. -/
def isSubstandardFloor (fk : FloorKind) : Bool :=
  match fk with
  | .standard => false
  | .basement => true
  | .rooftop => true

theorem isSubstandardFloor_standard_false :
    isSubstandardFloor .standard = false :=
  rfl

/-- Checks whether a listing carries a disproportionately high monthly maintenance fee. Outright sales never trigger this flag, and missing maintenance fees do not trigger it; for rentals, a fee of at least 30 manwon always triggers it, and for wolse listings with positive rent, a fee of at least 15 manwon that exceeds 30 percent of monthly rent also triggers it. -/
def isHighMaintenanceFee
    (deal : Deal)
    (monthlyRentManwon : Nat)
    (maintenanceFeeManwon : Option Nat) : Bool :=
  match deal with
  | .sale => false
  | .jeonse =>
    match maintenanceFeeManwon with
    | none => false
    | some fee => decide (fee ≥ 30)
  | .wolse =>
    match maintenanceFeeManwon with
    | none => false
    | some fee =>
      decide (fee ≥ 30 ∨ (monthlyRentManwon > 0 ∧ fee ≥ 15 ∧ 10 * fee > 3 * monthlyRentManwon))

theorem isHighMaintenanceFee_sale_false
    (monthlyRentManwon : Nat)
    (maintenanceFeeManwon : Option Nat) :
    isHighMaintenanceFee .sale monthlyRentManwon maintenanceFeeManwon = false :=
  rfl

theorem isHighMaintenanceFee_none_false
    (deal : Deal)
    (monthlyRentManwon : Nat) :
    isHighMaintenanceFee deal monthlyRentManwon none = false := by
  cases deal <;> rfl

theorem isHighMaintenanceFee_rental_ge30_true
    (deal : Deal)
    (hrental : deal ≠ .sale)
    (monthlyRentManwon fee : Nat)
    (hge : fee ≥ 30) :
    isHighMaintenanceFee deal monthlyRentManwon (some fee) = true := by
  cases deal with
  | sale => exact absurd rfl hrental
  | jeonse => simp [isHighMaintenanceFee, hge]
  | wolse => simp [isHighMaintenanceFee, hge]

example : isHighMaintenanceFee .wolse 50 (some 16) = true := by decide
example : isHighMaintenanceFee .wolse 50 (some 15) = false := by decide
example : isHighMaintenanceFee .wolse 40 (some 14) = false := by decide
example : isHighMaintenanceFee .jeonse 0 (some 30) = true := by decide
example : isHighMaintenanceFee .sale 0 (some 40) = false := by decide

/-- Collects all applicable housing trap warnings for a live listing. -/
def detectTraps
    (listing : Listing)
    (floorKind : FloorKind)
    (maintenanceFeeManwon : Option Nat)
    (hasShortTermKeyword hasPartialUnitKeyword : Bool) : List Trap :=
  (if classifyLeaseTerm listing.deal listing.amountManwon listing.monthlyRentManwon listing.leaseMonths hasShortTermKeyword = .shortTerm then [Trap.shortTerm] else []) ++
  (if classifyUnitScope listing.deal listing.amountManwon listing.monthlyRentManwon listing.peerMedianEffective240 hasPartialUnitKeyword = .partialUnit then [Trap.partialUnit] else []) ++
  (if isSubstandardFloor floorKind = true then [Trap.substandardFloor] else []) ++
  (if isHighMaintenanceFee listing.deal listing.monthlyRentManwon maintenanceFeeManwon = true then [Trap.highMaintenanceFee] else [])

theorem detectTraps_sale_noRentalTraps
    (listing : Listing)
    (hsale : listing.deal = .sale)
    (floorKind : FloorKind)
    (maintenanceFeeManwon : Option Nat)
    (hasShortTermKeyword hasPartialUnitKeyword : Bool) :
    Trap.shortTerm ∉ detectTraps listing floorKind maintenanceFeeManwon hasShortTermKeyword hasPartialUnitKeyword ∧
    Trap.partialUnit ∉ detectTraps listing floorKind maintenanceFeeManwon hasShortTermKeyword hasPartialUnitKeyword ∧
    Trap.highMaintenanceFee ∉ detectTraps listing floorKind maintenanceFeeManwon hasShortTermKeyword hasPartialUnitKeyword := by
  simp only [detectTraps, hsale, classifyLeaseTerm, classifyUnitScope, isHighMaintenanceFee]
  cases floorKind <;> simp [isSubstandardFloor]

example :
    detectTraps
      { housingType := .villa, deal := .wolse, amountManwon := 200, monthlyRentManwon := 50, floorSpace := some 30, locationId := 1 }
      .basement (some 16) false true = [.partialUnit, .substandardFloor, .highMaintenanceFee] := by
  decide

example :
    detectTraps
      { housingType := .apartment, deal := .sale, amountManwon := 120000, monthlyRentManwon := 0, floorSpace := some 84, locationId := 2 }
      .standard (some 40) true true = [] := by
  decide
