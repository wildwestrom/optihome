import Spec.Lemma
import Spec.Budget
import Spec.Outcome

/-- A kind of constraint loosening used when a search yields too few candidates. `RelaxationAction` intentionally never proposes enabling `includeShortTerm` or `includePartialUnit`, so searches with too few results do not lure users into short-term or split-unit partial rentals. -/
inductive RelaxationAction where
  /-- Increase the allowed commute travel time for a required commute constraint. -/
  | expandCommute
  /-- Raise the maximum budget cap for the active deal type. -/
  | increaseBudget
  /-- Include additional housing types beyond the current filter. -/
  | broadenHousingTypes
  /-- Include additional deal types beyond the current filter. -/
  | broadenDeals
  /-- Lower the minimum floor space requirement. -/
  | lowerMinFloorSpace
  deriving BEq, DecidableEq, Repr

/-- How a constraint relaxation is applied during a conversation. -/
inductive RelaxationMode where
  /-- Ask the user to confirm before changing their constraints. -/
  | propose
  /-- Relax constraints automatically in the background for quick, low-friction adjustments without extra user input. -/
  | autoApply
  deriving BEq, DecidableEq, Repr

/-- Checks whether a budget imposes spending limits on every cost component of a given deal type. Rejects treating a deposit-only cap as sufficient for `wolse`, because leaving monthly rent uncapped would admit arbitrarily expensive monthly rentals. -/
def Budget.capsDeal (budget : Budget) (deal : Deal) : Bool :=
  match deal with
  | .sale => budget.maxSale.isSome
  | .jeonse => budget.maxDeposit.isSome
  | .wolse => budget.maxDeposit.isSome && budget.maxMonthlyRent.isSome

/-- Checks whether a budget sets at least one spending limit across any deal type. -/
def Budget.hasAnyCap (budget : Budget) : Bool :=
  budget.maxSale.isSome || budget.maxDeposit.isSome || budget.maxMonthlyRent.isSome

private def allDeals : List Deal := [.sale, .jeonse, .wolse]

private lemma allDeals_filter_all_true (p : Deal → Bool)
    (h : ((allDeals.filter p).length == allDeals.length) = true) (d : Deal) :
    p d = true := by
  simp only [allDeals, List.filter] at h
  cases hs : p .sale <;> cases hj : p .jeonse <;> cases hw : p .wolse <;>
    simp [hs, hj, hw] at h
  cases d <;> assumption

private lemma allDeals_filter_true_of_contains (p : Deal → Bool) (d : Deal)
    (h : (allDeals.filter p).contains d = true) :
    p d = true := by
  cases d <;> simp only [allDeals, List.filter] at h <;>
    cases hs : p .sale <;> cases hj : p .jeonse <;> cases hw : p .wolse <;>
    simp_all <;> exact absurd h (by decide)

private lemma allDeals_filter_contains_of_true (p : Deal → Bool) (d : Deal)
    (hd : p d = true) :
    (allDeals.filter p).contains d = true := by
  cases d <;> simp only [allDeals, List.filter] <;>
    cases hs : p .sale <;> cases hj : p .jeonse <;> cases hw : p .wolse <;>
    simp_all <;> decide

/-- Computes the expanded deal filter produced when loosening deal types without admitting uncapped deal types under an active budget. Returns `none` when all deal types are already open, when no budget cap is active, or when every deal type is covered by the current filter or a budget cap; otherwise returns `some target` containing only the current deals plus newly capped deals. -/
def broadenedDeals (currentDeals : Option (List Deal)) (budget : Budget) : Option (List Deal) :=
  match currentDeals with
  | none => none
  | some current =>
    if !budget.hasAnyCap then
      none
    else
      let target := allDeals.filter (fun d => current.contains d || budget.capsDeal d)
      if target.length == allDeals.length then
        none
      else
        some target

theorem broadenedDeals_no_uncapped_new_deal
    (current : List Deal)
    (budget : Budget)
    (d : Deal)
    (hcap : budget.hasAnyCap = true)
    (hnew : current.contains d = false)
    (hincluded :
      match broadenedDeals (some current) budget with
      | none => True
      | some target => target.contains d = true) :
    budget.capsDeal d = true := by
  simp only [broadenedDeals, hcap, Bool.not_true, Bool.false_eq_true, ↓reduceIte] at hincluded
  by_cases hlen : ((allDeals.filter (fun d => current.contains d || budget.capsDeal d)).length == allDeals.length) = true
  · have hp := allDeals_filter_all_true (fun x => current.contains x || budget.capsDeal x) hlen d
    simp [hnew] at hp
    exact hp
  · simp only [hlen] at hincluded
    have hp := allDeals_filter_true_of_contains (fun x => current.contains x || budget.capsDeal x) d hincluded
    simp [hnew] at hp
    exact hp

theorem broadenedDeals_preserves_current
    (current : List Deal)
    (budget : Budget)
    (d : Deal)
    (hcur : current.contains d = true) :
    match broadenedDeals (some current) budget with
    | none => True
    | some target => target.contains d = true := by
  simp only [broadenedDeals]
  by_cases hnocap : (!budget.hasAnyCap) = true
  · simp [hnocap]
  · simp only [hnocap]
    by_cases hlen : ((allDeals.filter (fun d => current.contains d || budget.capsDeal d)).length == allDeals.length) = true
    · simp [hlen]
    · simp only [hlen]
      exact allDeals_filter_contains_of_true
        (fun x => current.contains x || budget.capsDeal x) d (by simp [hcur])

example :
    let budget : Budget := { maxSale := none, maxDeposit := some 15000, maxMonthlyRent := some 60 }
    broadenedDeals (some [.wolse]) budget = some [.jeonse, .wolse] := by
  decide

/-- Checks whether loosening the deal filter can safely add at least one new deal type under the active budget. -/
def canBroadenDeals (currentDeals : Option (List Deal)) (budget : Budget) : Bool :=
  match currentDeals with
  | none => false
  | some current =>
    allDeals.any (fun d => !current.contains d && (!budget.hasAnyCap || budget.capsDeal d))

theorem canBroadenDeals_none_false (budget : Budget) :
    canBroadenDeals none budget = false :=
  rfl

theorem canBroadenDeals_false_when_all_new_uncapped
    (current : List Deal)
    (budget : Budget)
    (hcap : budget.hasAnyCap = true)
    (hnoNewCap : ∀ d : Deal, current.contains d = false → budget.capsDeal d = false) :
    canBroadenDeals (some current) budget = false := by
  simp only [canBroadenDeals, allDeals, List.any, hcap, Bool.not_true, Bool.false_or]
  have hs : (!current.contains .sale && budget.capsDeal .sale) = false := by
    cases h : current.contains .sale
    · simp [hnoNewCap .sale h]
    · simp
  have hj : (!current.contains .jeonse && budget.capsDeal .jeonse) = false := by
    cases h : current.contains .jeonse
    · simp [hnoNewCap .jeonse h]
    · simp
  have hw : (!current.contains .wolse && budget.capsDeal .wolse) = false := by
    cases h : current.contains .wolse
    · simp [hnoNewCap .wolse h]
    · simp
  simp [hs, hj, hw]

example :
    let budget : Budget := { maxSale := none, maxDeposit := some 15000, maxMonthlyRent := some 60 }
    canBroadenDeals (some [.wolse]) budget = true := by
  decide

example :
    let budget : Budget := { maxSale := none, maxDeposit := some 30000, maxMonthlyRent := none }
    canBroadenDeals (some [.jeonse]) budget = false := by
  decide

example :
    let budget : Budget := { maxSale := some 80000, maxDeposit := none, maxMonthlyRent := none }
    canBroadenDeals (some [.sale]) budget = false := by
  decide
