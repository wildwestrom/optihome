import Spec.Lemma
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
