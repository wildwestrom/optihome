/**
 * Residential building categories for live Naver Land listings.
 * Mirrors `Spec.Housing.HousingType`.
 */
export const HOUSING_TYPES = ['apartment', 'villa', 'officetel', 'house'] as const;
export type HousingType = (typeof HOUSING_TYPES)[number];

/**
 * Transaction or lease structure for a housing listing.
 * Mirrors `Spec.Housing.Deal`.
 */
export const DEALS = ['sale', 'jeonse', 'wolse'] as const;
export type Deal = (typeof DEALS)[number];

/**
 * Whether a listing is a standard long-term lease/sale or a short-term rental (단기임대).
 * Mirrors `Spec.Housing.LeaseTerm`.
 */
export const LEASE_TERMS = ['standard', 'shortTerm'] as const;
export type LeaseTerm = (typeof LEASE_TERMS)[number];

/**
 * Whether a listing covers an entire legal dwelling unit or only a subdivided portion.
 * Mirrors `Spec.Housing.UnitScope`.
 */
export const UNIT_SCOPES = ['wholeUnit', 'partialUnit'] as const;
export type UnitScope = (typeof UNIT_SCOPES)[number];
