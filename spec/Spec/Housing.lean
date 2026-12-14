import Spec.Lemma

/-- The category of residential building for a live housing listing. Covers the four residential property types available on Naver Land: apartments, villas, officetels, and detached or multi-family houses. -/
inductive HousingType where
  /-- An apartment unit in a multi-story apartment complex. -/
  | apartment
  /-- A low-rise multi-family house (row house or multi-household building / 빌라). -/
  | villa
  /-- A studio or residential officetel unit. -/
  | officetel
  /-- A detached or multi-family single-building house (단독/다가구). -/
  | house
  deriving BEq, DecidableEq, Repr

/-- The transaction or lease structure for a housing listing. -/
inductive Deal where
  /-- Outright purchase of the property. -/
  | sale
  /-- Lump-sum refundable deposit lease with no monthly rent. -/
  | jeonse
  /-- Lease combining a refundable deposit with recurring monthly rent. -/
  | wolse
  deriving BEq, DecidableEq, Repr

/-- Whether a housing listing is a normal long-term lease or a short-term rental. We kept `Deal` as `sale | jeonse | wolse` rather than adding a fourth `Deal.shortTerm` variant because a short-term rental is still financially a deposit-plus-monthly-rent (`wolse`) deal and should not complicate `sale` or `jeonse` handling or deal-type grouping. -/
inductive LeaseTerm where
  /-- A normal long-term lease or non-short-term transaction. -/
  | standard
  /-- A short-term rental (단기임대). -/
  | shortTerm
  deriving BEq, DecidableEq, Repr

/-- Whether a housing listing covers an entire legal dwelling unit or only a subdivided portion of one. Under the Korean Building Act, a split-unit apartment (`세대분리형`) is registered as a single unit, so live Naver Land listings report the full combined floor area even when only an attached studio (`부분임대` / `분리세대`) or shared room (`쉐어하우스`) is being rented. -/
inductive UnitScope where
  /-- An entire legal dwelling unit (always true for outright sales). -/
  | wholeUnit
  /-- A partial-unit rental such as a split-unit studio, partial lease, or sharehouse room. -/
  | partialUnit
  deriving BEq, DecidableEq, Repr
