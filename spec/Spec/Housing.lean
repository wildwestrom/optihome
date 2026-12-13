import Spec.Lemma

/-- The category of residential building in the housing dataset. Detached and multi-family single-building houses were removed because Naver Land's complex-based live listing lookup does not support them. -/
inductive HousingType where
  /-- An apartment unit in a multi-story apartment complex. -/
  | apartment
  /-- A low-rise multi-family house (row house or multi-household building). -/
  | villa
  /-- A studio or residential officetel unit. -/
  | officetel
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

/-- Whether a housing listing covers an entire legal dwelling unit or only a subdivided portion of one. Under the Korean Building Act, a split-unit apartment (`세대분리형`) is registered as a single unit, so both MOLIT transaction records and Naver Land listings report the full combined floor area even when only an attached studio (`부분임대` / `분리세대`) or shared room (`쉐어하우스`) is being rented. -/
inductive UnitScope where
  /-- An entire legal dwelling unit (always true for outright sales). -/
  | wholeUnit
  /-- A partial-unit rental such as a split-unit studio, partial lease, or sharehouse room. -/
  | partialUnit
  deriving BEq, DecidableEq, Repr

/-- How accurately a housing location was geocoded; un-geocoded records (`none`) are excluded before entering the core model. -/
inductive Precision where
  /-- Matched to an exact lot-number (jibun) address. -/
  | jibun
  /-- Matched to a specific road-name building address. -/
  | roadAddr
  /-- Matched to a road within a specific neighborhood (dong). -/
  | roadDong
  /-- Matched to a road without a building number. -/
  | road
  /-- Matched only to the neighborhood (dong) level. -/
  | dong
  deriving BEq, DecidableEq, Repr
