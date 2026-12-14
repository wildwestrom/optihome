import type { Budget, FloorSpace } from '../domain/budget';
import { createEmptySearchCriteria, type SearchCriteria } from '../domain/criteria';
import { DEALS, HOUSING_TYPES, type Deal, type HousingType } from '../domain/housing';

export const FILTER_FIELD_KINDS = [
  'housingTypes',
  'deals',
  'maxSale',
  'maxDeposit',
  'maxMonthlyRent',
  'minFloorSpace',
  'maxFloorSpace',
] as const;

export type FilterFieldKind = (typeof FILTER_FIELD_KINDS)[number];

/** Naver Land encodes dealPrice / warrantyPrice / rentPrice in KRW (원), while domain Budget uses manwon (만원). */
export const WON_PER_MANWON = 10_000;
const NAVER_PRICE_INFINITY_THRESHOLD = 999_999_990_000;
const NAVER_SPACE_INFINITY_THRESHOLD = 100_000;

export const HOUSING_TYPE_TO_NAVER_CODE: Record<HousingType, string> = {
  apartment: 'A01',
  officetel: 'A02',
  villa: 'C02',
  house: 'C03',
};

const NAVER_CODE_TO_HOUSING_TYPE: Readonly<Record<string, HousingType>> = {
  A01: 'apartment',
  A04: 'apartment',
  APT: 'apartment',
  A02: 'officetel',
  OPST: 'officetel',
  C01: 'villa',
  C02: 'villa',
  A05: 'villa',
  A06: 'villa',
  A07: 'villa',
  VL: 'villa',
  C03: 'house',
  DDDGG: 'house',
  JUTE: 'house',
};

export const DEAL_TO_NAVER_CODE: Record<Deal, string> = {
  sale: 'A1',
  jeonse: 'B1',
  wolse: 'B2',
};

const NAVER_CODE_TO_DEAL: Readonly<Record<string, Deal>> = {
  A1: 'sale',
  B1: 'jeonse',
  B2: 'wolse',
};

/**
 * Exact `fin.land.naver.com/map` query parameter keys (matching Naver's Next.js URL codec).
 * - `dealPrice`, `warrantyPrice`, `rentPrice`: `min-max` in KRW (원)
 * - `space`: `min-max` in ㎡ (`0-Infinity` when unbounded)
 * - `exclusiveSpaceMode`: `"true"` when filtering by exclusive floor space (전용면적)
 */
export const NAVER_URL_PARAMS = {
  realEstateTypes: 'realEstateTypes',
  tradeTypes: 'tradeTypes',
  dealPrice: 'dealPrice',
  warrantyPrice: 'warrantyPrice',
  rentPrice: 'rentPrice',
  space: 'space',
  exclusiveSpaceMode: 'exclusiveSpaceMode',
} as const;

const LEGACY_PARAM_ALIASES = {
  dealPriceMax: 'dealPriceMax',
  warrantPriceMax: 'warrantPriceMax',
  rentPriceMax: 'rentPriceMax',
  spaceMin: 'spaceMin',
  spaceMax: 'spaceMax',
  areaMin: 'areaMin',
  areaMax: 'areaMax',
} as const;

const CODE_DELIMITER = '-';
const CODE_SPLIT_REGEX = /[-:,]+/;

export interface ParsedUrlCriteria {
  readonly housingTypes: HousingType[];
  readonly deals: Deal[];
  readonly budget: Budget;
  readonly minFloorSpace: FloorSpace | null;
  readonly maxFloorSpace: FloorSpace | null;
}

export interface SerializeUrlOptions {
  /**
   * Filter fields that may be represented in the URL. Defaults to all supported
   * filter fields; any field excluded here is reported in `unrepresentedFilters`
   * so the caller can apply (or clear) it via DOM popover fallback.
   */
  readonly supportedUrlFilters?: readonly FilterFieldKind[];
}

export interface SerializedFilterUrl {
  readonly url: string;
  readonly changed: boolean;
  /** Active filter fields written into the URL query string. */
  readonly appliedViaUrl: FilterFieldKind[];
  /** All filter fields managed by the URL (both active and cleared). */
  readonly urlManagedFilters: FilterFieldKind[];
  /** Filter fields excluded from URL representation that must be synced via DOM fallback. */
  readonly unrepresentedFilters: FilterFieldKind[];
}

interface FilterFieldDescriptor {
  readonly isActive: (criteria: SearchCriteria) => boolean;
  readonly writeToParams: (params: URLSearchParams, criteria: SearchCriteria) => void;
  readonly matchesParsed: (desired: SearchCriteria, actual: ParsedUrlCriteria) => boolean;
}

function toUrl(input: string | URL): URL {
  return input instanceof URL ? new URL(input.toString()) : new URL(input);
}

function parseNonNegativeInt(raw: string | null): number | null {
  if (raw === null) {
    return null;
  }
  const trimmed = raw.trim();
  if (trimmed === '') {
    return null;
  }
  const parsed = Number(trimmed);
  if (!Number.isFinite(parsed) || parsed < 0) {
    return null;
  }
  return Math.round(parsed);
}

function normalizeNonNegativeInt(value: number | null): number | null {
  if (value === null || !Number.isFinite(value) || value < 0) {
    return null;
  }
  return Math.round(value);
}

function parseRangeBound(raw: string | undefined, infinityThreshold: number): number | null {
  if (!raw) {
    return null;
  }
  const trimmed = raw.trim();
  if (!trimmed || trimmed.toLowerCase() === 'infinity') {
    return null;
  }
  const parsed = Number(trimmed);
  if (!Number.isFinite(parsed) || parsed < 0 || parsed >= infinityThreshold) {
    return null;
  }
  return parsed;
}

function parseRangeParam(
  raw: string | null,
  infinityThreshold: number,
): { readonly min: number | null; readonly max: number | null } {
  if (!raw) {
    return { min: null, max: null };
  }
  const parts = raw.split('-');
  if (parts.length < 2) {
    return { min: null, max: null };
  }
  const minRaw = parseRangeBound(parts[0], infinityThreshold);
  const maxRaw = parseRangeBound(parts[1], infinityThreshold);
  return {
    min: minRaw !== null && minRaw > 0 ? Math.round(minRaw) : null,
    max: maxRaw !== null ? Math.round(maxRaw) : null,
  };
}

function parsePriceMaxManwon(
  params: URLSearchParams,
  rangeKey: string,
  legacyKey: string,
): number | null {
  const range = parseRangeParam(params.get(rangeKey), NAVER_PRICE_INFINITY_THRESHOLD);
  if (range.max !== null) {
    return Math.round(range.max / WON_PER_MANWON);
  }
  return parseNonNegativeInt(params.get(legacyKey));
}

function splitCodes(raw: string | null): string[] {
  if (!raw) {
    return [];
  }
  return raw
    .split(CODE_SPLIT_REGEX)
    .map((token) => token.trim().toUpperCase())
    .filter((token) => token.length > 0);
}

function uniquePreservingOrder<T>(items: readonly T[]): T[] {
  const seen = new Set<T>();
  const result: T[] = [];
  for (const item of items) {
    if (!seen.has(item)) {
      seen.add(item);
      result.push(item);
    }
  }
  return result;
}

function sameSet<T>(left: readonly T[], right: readonly T[]): boolean {
  const leftSet = new Set(left);
  const rightSet = new Set(right);
  if (leftSet.size !== rightSet.size) {
    return false;
  }
  for (const item of leftSet) {
    if (!rightSet.has(item)) {
      return false;
    }
  }
  return true;
}

function createPriceFieldDescriptor(
  paramKey: string,
  legacyKey: string,
  readDesired: (criteria: SearchCriteria) => number | null,
  readActual: (parsed: ParsedUrlCriteria) => number | null,
): FilterFieldDescriptor {
  return {
    isActive: (criteria) => normalizeNonNegativeInt(readDesired(criteria)) !== null,
    writeToParams: (params, criteria) => {
      params.delete(legacyKey);
      const normalized = normalizeNonNegativeInt(readDesired(criteria));
      if (normalized === null) {
        params.delete(paramKey);
      } else {
        params.set(paramKey, `0-${normalized * WON_PER_MANWON}`);
      }
    },
    matchesParsed: (desired, actual) =>
      normalizeNonNegativeInt(readDesired(desired)) === readActual(actual),
  };
}

function writeSpaceRangeToParams(
  params: URLSearchParams,
  minSpace: number | null,
  maxSpace: number | null,
): void {
  params.delete(LEGACY_PARAM_ALIASES.spaceMin);
  params.delete(LEGACY_PARAM_ALIASES.spaceMax);
  params.delete(LEGACY_PARAM_ALIASES.areaMin);
  params.delete(LEGACY_PARAM_ALIASES.areaMax);

  const normalizedMin = normalizeNonNegativeInt(minSpace);
  const normalizedMax = normalizeNonNegativeInt(maxSpace);
  const effectiveMin = normalizedMin !== null && normalizedMin > 0 ? normalizedMin : null;

  if (effectiveMin === null && normalizedMax === null) {
    params.delete(NAVER_URL_PARAMS.space);
    params.delete(NAVER_URL_PARAMS.exclusiveSpaceMode);
    return;
  }

  const minToken = effectiveMin ?? 0;
  const maxToken = normalizedMax !== null ? String(normalizedMax) : 'Infinity';
  params.set(NAVER_URL_PARAMS.space, `${minToken}-${maxToken}`);
  params.set(NAVER_URL_PARAMS.exclusiveSpaceMode, 'true');
}

const FILTER_FIELD_DESCRIPTORS: Record<FilterFieldKind, FilterFieldDescriptor> = {
  housingTypes: {
    isActive: (criteria) => criteria.housingTypes.length > 0,
    writeToParams: (params, criteria) => {
      const codes = uniquePreservingOrder(criteria.housingTypes).map(
        (type) => HOUSING_TYPE_TO_NAVER_CODE[type],
      );
      if (codes.length > 0) {
        params.set(NAVER_URL_PARAMS.realEstateTypes, codes.join(CODE_DELIMITER));
      } else {
        params.delete(NAVER_URL_PARAMS.realEstateTypes);
      }
    },
    matchesParsed: (desired, actual) => sameSet(desired.housingTypes, actual.housingTypes),
  },
  deals: {
    isActive: (criteria) => criteria.deals.length > 0,
    writeToParams: (params, criteria) => {
      const codes = uniquePreservingOrder(criteria.deals).map(
        (deal) => DEAL_TO_NAVER_CODE[deal],
      );
      if (codes.length > 0) {
        params.set(NAVER_URL_PARAMS.tradeTypes, codes.join(CODE_DELIMITER));
      } else {
        params.delete(NAVER_URL_PARAMS.tradeTypes);
      }
    },
    matchesParsed: (desired, actual) => sameSet(desired.deals, actual.deals),
  },
  maxSale: createPriceFieldDescriptor(
    NAVER_URL_PARAMS.dealPrice,
    LEGACY_PARAM_ALIASES.dealPriceMax,
    (c) => c.budget.maxSale,
    (p) => p.budget.maxSale,
  ),
  maxDeposit: createPriceFieldDescriptor(
    NAVER_URL_PARAMS.warrantyPrice,
    LEGACY_PARAM_ALIASES.warrantPriceMax,
    (c) => c.budget.maxDeposit,
    (p) => p.budget.maxDeposit,
  ),
  maxMonthlyRent: createPriceFieldDescriptor(
    NAVER_URL_PARAMS.rentPrice,
    LEGACY_PARAM_ALIASES.rentPriceMax,
    (c) => c.budget.maxMonthlyRent,
    (p) => p.budget.maxMonthlyRent,
  ),
  minFloorSpace: {
    isActive: (criteria) => {
      const normalized = normalizeNonNegativeInt(criteria.minFloorSpace);
      return normalized !== null && normalized > 0;
    },
    writeToParams: (params, criteria) => {
      const existing = parseRangeParam(
        params.get(NAVER_URL_PARAMS.space),
        NAVER_SPACE_INFINITY_THRESHOLD,
      );
      writeSpaceRangeToParams(params, criteria.minFloorSpace, existing.max);
    },
    matchesParsed: (desired, actual) => {
      const normalized = normalizeNonNegativeInt(desired.minFloorSpace);
      const expected = normalized !== null && normalized > 0 ? normalized : null;
      return expected === actual.minFloorSpace;
    },
  },
  maxFloorSpace: {
    isActive: (criteria) => normalizeNonNegativeInt(criteria.maxFloorSpace) !== null,
    writeToParams: (params, criteria) => {
      const existing = parseRangeParam(
        params.get(NAVER_URL_PARAMS.space),
        NAVER_SPACE_INFINITY_THRESHOLD,
      );
      writeSpaceRangeToParams(params, existing.min, criteria.maxFloorSpace);
    },
    matchesParsed: (desired, actual) =>
      normalizeNonNegativeInt(desired.maxFloorSpace) === actual.maxFloorSpace,
  },
};

/**
 * Serializes `SearchCriteria` filter fields into a `fin.land.naver.com/map` URL
 * while preserving unrelated query parameters (map center, zoom, etc.) and hash.
 */
export function serializeCriteriaToUrl(
  criteria: SearchCriteria,
  baseUrl: string | URL,
  options: SerializeUrlOptions = {},
): SerializedFilterUrl {
  const initialUrl = toUrl(baseUrl);
  const nextUrl = toUrl(initialUrl);
  const params = nextUrl.searchParams;
  const supported = new Set<FilterFieldKind>(
    options.supportedUrlFilters ?? FILTER_FIELD_KINDS,
  );

  const appliedViaUrl: FilterFieldKind[] = [];
  const urlManagedFilters: FilterFieldKind[] = [];
  const unrepresentedFilters: FilterFieldKind[] = [];

  for (const field of FILTER_FIELD_KINDS) {
    const descriptor = FILTER_FIELD_DESCRIPTORS[field];
    if (supported.has(field)) {
      descriptor.writeToParams(params, criteria);
      urlManagedFilters.push(field);
      if (descriptor.isActive(criteria)) {
        appliedViaUrl.push(field);
      }
    } else {
      unrepresentedFilters.push(field);
    }
  }

  const nextHref = nextUrl.toString();
  return {
    url: nextHref,
    changed: nextHref !== initialUrl.toString(),
    appliedViaUrl,
    urlManagedFilters,
    unrepresentedFilters,
  };
}

/**
 * Parses active Naver Land filter parameters from a `fin.land.naver.com/map` URL.
 */
export function parseCriteriaFromUrl(url: string | URL): ParsedUrlCriteria {
  const parsedUrl = toUrl(url);
  const params = parsedUrl.searchParams;

  const housingSet = new Set<HousingType>();
  for (const code of splitCodes(params.get(NAVER_URL_PARAMS.realEstateTypes))) {
    const mapped = NAVER_CODE_TO_HOUSING_TYPE[code];
    if (mapped) {
      housingSet.add(mapped);
    }
  }
  const housingTypes = HOUSING_TYPES.filter((type) => housingSet.has(type));

  const dealSet = new Set<Deal>();
  for (const code of splitCodes(params.get(NAVER_URL_PARAMS.tradeTypes))) {
    const mapped = NAVER_CODE_TO_DEAL[code];
    if (mapped) {
      dealSet.add(mapped);
    }
  }
  const deals = DEALS.filter((deal) => dealSet.has(deal));

  const maxSale = parsePriceMaxManwon(
    params,
    NAVER_URL_PARAMS.dealPrice,
    LEGACY_PARAM_ALIASES.dealPriceMax,
  );
  const maxDeposit = parsePriceMaxManwon(
    params,
    NAVER_URL_PARAMS.warrantyPrice,
    LEGACY_PARAM_ALIASES.warrantPriceMax,
  );
  const maxMonthlyRent = parsePriceMaxManwon(
    params,
    NAVER_URL_PARAMS.rentPrice,
    LEGACY_PARAM_ALIASES.rentPriceMax,
  );

  const spaceRange = parseRangeParam(
    params.get(NAVER_URL_PARAMS.space),
    NAVER_SPACE_INFINITY_THRESHOLD,
  );
  const minFloorSpace =
    spaceRange.min ??
    parseNonNegativeInt(params.get(LEGACY_PARAM_ALIASES.spaceMin)) ??
    parseNonNegativeInt(params.get(LEGACY_PARAM_ALIASES.areaMin));
  const maxFloorSpace =
    spaceRange.max ??
    parseNonNegativeInt(params.get(LEGACY_PARAM_ALIASES.spaceMax)) ??
    parseNonNegativeInt(params.get(LEGACY_PARAM_ALIASES.areaMax));

  return {
    housingTypes,
    deals,
    budget: {
      maxSale,
      maxDeposit,
      maxMonthlyRent,
    },
    minFloorSpace,
    maxFloorSpace,
  };
}

/**
 * Merges active `fin.land.naver.com/map` URL filter parameters into an existing
 * `SearchCriteria`, preserving non-URL state (`commutes` and `hideTraps`).
 */
export function syncCriteriaFromUrl(
  url: string | URL,
  existing: SearchCriteria = createEmptySearchCriteria(),
): SearchCriteria {
  const parsed = parseCriteriaFromUrl(url);
  return {
    housingTypes: parsed.housingTypes,
    deals: parsed.deals,
    budget: parsed.budget,
    minFloorSpace: parsed.minFloorSpace,
    maxFloorSpace: parsed.maxFloorSpace,
    commutes: [...existing.commutes],
    hideTraps: existing.hideTraps,
  };
}

/**
 * Compares desired `SearchCriteria` against the actual resulting page URL to detect
 * any filter fields (including cleared fields) that were not retained by the SPA router
 * and need DOM fallback.
 */
export function findUnappliedUrlFilters(
  desired: SearchCriteria,
  actualUrl: string | URL,
  fieldsToCheck: readonly FilterFieldKind[] = FILTER_FIELD_KINDS,
): FilterFieldKind[] {
  const actual = parseCriteriaFromUrl(actualUrl);
  return fieldsToCheck.filter(
    (field) => !FILTER_FIELD_DESCRIPTORS[field].matchesParsed(desired, actual),
  );
}
