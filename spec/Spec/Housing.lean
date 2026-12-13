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
