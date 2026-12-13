import Spec.Lemma
import Spec.Housing

/-- Floor area in the configured display unit (currently square meters, swappable to pyeong). -/
abbrev FloorSpace := Nat

/-- Maximum spending limits for housing search, expressed in manwon (10,000 KRW). -/
structure Budget where
  /-- Maximum purchase price in manwon for `sale` transactions, if capped. -/
  maxSale : Option Nat
  /-- Maximum deposit in manwon for `jeonse` and `wolse` transactions, if capped. -/
  maxDeposit : Option Nat
  /-- Maximum monthly rent in manwon for `wolse` transactions, if capped. -/
  maxMonthlyRent : Option Nat
  deriving BEq, DecidableEq, Repr

/-- A single geocoded historical real-estate transaction record. -/
structure Transaction where
  /-- The residential building category of the transacted property. -/
  housingType : HousingType
  /-- Whether the transaction was a sale, jeonse, or wolse. -/
  deal : Deal
  /-- Sale price or lease deposit in manwon. -/
  amountManwon : Nat
  /-- Monthly rent in manwon (zero for sale and jeonse). -/
  monthlyRentManwon : Nat
  /-- Exclusive floor space in the configured unit, when recorded. -/
  floorSpace : Option FloorSpace
  /-- Identifier of the geocoded building or location. -/
  locationId : Nat
  /-- Geocoding accuracy of the transaction's location; functionally determined by `locationId`. -/
  precision : Precision
  /-- Contract date represented as a monotonically increasing number for ordering transaction recency. -/
  contractDate : Nat
  deriving BEq, DecidableEq, Repr

/-- Checks whether a transaction is affordable under a budget; `none` caps impose no limit for that component. -/
def Budget.matches (budget : Budget) (tx : Transaction) : Bool :=
  match tx.deal with
  | .sale =>
    match budget.maxSale with
    | some cap => tx.amountManwon ≤ cap
    | none => true
  | .jeonse =>
    match budget.maxDeposit with
    | some cap => tx.amountManwon ≤ cap
    | none => true
  | .wolse =>
    let depositOk :=
      match budget.maxDeposit with
      | some dep => tx.amountManwon ≤ dep
      | none => true
    let rentOk :=
      match budget.maxMonthlyRent with
      | some rent => tx.monthlyRentManwon ≤ rent
      | none => true
    depositOk && rentOk
