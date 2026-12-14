import { describe, expect, it } from 'vitest';
import { createCommuteConstraint } from '../domain/commute';
import {
  createEmptySearchCriteria,
  type SearchCriteria,
} from '../domain/criteria';
import { DEALS, HOUSING_TYPES, type Deal, type HousingType } from '../domain/housing';
import {
  parseCriteriaFromUrl,
  serializeCriteriaToUrl,
  syncCriteriaFromUrl,
} from './filterUrl';

const BASE_MAP_URL = 'https://fin.land.naver.com/map?center=37.4979-127.0276&zoom=15';

function subsets<T>(items: readonly T[]): T[][] {
  const result: T[][] = [[]];
  for (const item of items) {
    const existing = result.slice();
    for (const subset of existing) {
      result.push([...subset, item]);
    }
  }
  return result;
}

describe('fin.land.naver.com URL filter codec', () => {
  it('round-trips every HousingType combination through fin.land.naver.com/map URL params', () => {
    const allHousingSubsets: HousingType[][] = subsets(HOUSING_TYPES);
    expect(allHousingSubsets).toHaveLength(16);

    for (const housingTypes of allHousingSubsets) {
      const criteria: SearchCriteria = {
        ...createEmptySearchCriteria(),
        housingTypes,
      };
      const serialized = serializeCriteriaToUrl(criteria, BASE_MAP_URL);
      const parsed = parseCriteriaFromUrl(serialized.url);

      expect(parsed.housingTypes).toEqual(housingTypes);
    }
  });

  it('round-trips every Deal combination through fin.land.naver.com/map URL params', () => {
    const allDealSubsets: Deal[][] = subsets(DEALS);
    expect(allDealSubsets).toHaveLength(8);

    for (const deals of allDealSubsets) {
      const criteria: SearchCriteria = {
        ...createEmptySearchCriteria(),
        deals,
      };
      const serialized = serializeCriteriaToUrl(criteria, BASE_MAP_URL);
      const parsed = parseCriteriaFromUrl(serialized.url);

      expect(parsed.deals).toEqual(deals);
    }
  });

  it('serializes housingTypes, deals, budget, and floor space into expected Naver Land query params', () => {
    const criteria: SearchCriteria = {
      housingTypes: ['apartment', 'officetel', 'villa', 'house'],
      deals: ['sale', 'jeonse', 'wolse'],
      budget: {
        maxSale: 80000,
        maxDeposit: 30000,
        maxMonthlyRent: 120,
      },
      minFloorSpace: 33,
      maxFloorSpace: 85,
      commutes: [],
      hideTraps: false,
    };

    const result = serializeCriteriaToUrl(criteria, BASE_MAP_URL);
    const parsedUrl = new URL(result.url);

    expect(result.changed).toBe(true);
    expect(result.unrepresentedFilters).toEqual([]);
    expect(parsedUrl.searchParams.get('center')).toBe('37.4979-127.0276');
    expect(parsedUrl.searchParams.get('zoom')).toBe('15');
    expect(parsedUrl.searchParams.get('realEstateTypes')).toBe('A01-A02-C02-C03');
    expect(parsedUrl.searchParams.get('tradeTypes')).toBe('A1-B1-B2');
    expect(parsedUrl.searchParams.get('dealPrice')).toBe('0-800000000');
    expect(parsedUrl.searchParams.get('warrantyPrice')).toBe('0-300000000');
    expect(parsedUrl.searchParams.get('rentPrice')).toBe('0-1200000');
    expect(parsedUrl.searchParams.get('space')).toBe('33-85');
    expect(parsedUrl.searchParams.get('exclusiveSpaceMode')).toBe('true');
  });

  it('removes cleared filter params while preserving unrelated map query params and hash', () => {
    const urlWithFilters =
      'https://fin.land.naver.com/map?center=37.5-127.0&zoom=14&realEstateTypes=A01&tradeTypes=B1&warrantyPrice=0-200000000&space=40-Infinity&exclusiveSpaceMode=true#panel';
    const empty = createEmptySearchCriteria();

    const result = serializeCriteriaToUrl(empty, urlWithFilters);
    const parsedUrl = new URL(result.url);

    expect(result.changed).toBe(true);
    expect(parsedUrl.searchParams.get('center')).toBe('37.5-127.0');
    expect(parsedUrl.searchParams.get('zoom')).toBe('14');
    expect(parsedUrl.hash).toBe('#panel');
    expect(parsedUrl.searchParams.has('realEstateTypes')).toBe(false);
    expect(parsedUrl.searchParams.has('tradeTypes')).toBe(false);
    expect(parsedUrl.searchParams.has('warrantyPrice')).toBe(false);
    expect(parsedUrl.searchParams.has('space')).toBe(false);
    expect(parsedUrl.searchParams.has('exclusiveSpaceMode')).toBe(false);
  });

  it('reports changed=false when serialized URL matches the current URL', () => {
    const criteria: SearchCriteria = {
      ...createEmptySearchCriteria(),
      housingTypes: ['apartment'],
      deals: ['jeonse'],
      budget: { maxSale: null, maxDeposit: 50000, maxMonthlyRent: null },
    };

    const first = serializeCriteriaToUrl(criteria, BASE_MAP_URL);
    const second = serializeCriteriaToUrl(criteria, first.url);

    expect(second.changed).toBe(false);
    expect(second.url).toBe(first.url);
  });

  it('parses legacy and alternate Naver Land codes and delimiters into canonical domain values', () => {
    const url =
      'https://fin.land.naver.com/map?realEstateTypes=APT:OPST,VL:DDDGG:UNKNOWN&tradeTypes=A1:B2:B3&dealPriceMax=95000&warrantPriceMax=10000&rentPriceMax=80&areaMin=25&areaMax=66';

    const parsed = parseCriteriaFromUrl(url);

    expect(parsed).toEqual({
      housingTypes: ['apartment', 'villa', 'officetel', 'house'],
      deals: ['sale', 'wolse'],
      budget: {
        maxSale: 95000,
        maxDeposit: 10000,
        maxMonthlyRent: 80,
      },
      minFloorSpace: 25,
      maxFloorSpace: 66,
    });
  });

  it('ignores malformed or negative numeric query params when parsing', () => {
    const url =
      'https://fin.land.naver.com/map?dealPriceMax=-500&warrantPriceMax=abc&rentPriceMax=&spaceMin=NaN&spaceMax=72.6';

    const parsed = parseCriteriaFromUrl(url);

    expect(parsed.budget).toEqual({
      maxSale: null,
      maxDeposit: null,
      maxMonthlyRent: null,
    });
    expect(parsed.minFloorSpace).toBeNull();
    expect(parsed.maxFloorSpace).toBe(73);
  });

  it('recovers manual URL filter edits into SearchCriteria without losing commutes or hideTraps', () => {
    const existing: SearchCriteria = {
      housingTypes: ['apartment'],
      deals: ['sale'],
      budget: { maxSale: 90000, maxDeposit: null, maxMonthlyRent: null },
      minFloorSpace: 59,
      maxFloorSpace: null,
      commutes: [
        createCommuteConstraint({
          label: '강남역',
          maxTravelMinutes: 30,
          priority: 'required',
          transportMode: 'publicTransit',
        }),
      ],
      hideTraps: true,
    };

    const manuallyEditedUrl =
      'https://fin.land.naver.com/map?center=37.5-127.0&realEstateTypes=A02-C02&tradeTypes=B1-B2&warrantyPrice=0-150000000&rentPrice=0-900000&space=20-45';

    const synced = syncCriteriaFromUrl(manuallyEditedUrl, existing);

    expect(synced).toEqual({
      housingTypes: ['villa', 'officetel'],
      deals: ['jeonse', 'wolse'],
      budget: {
        maxSale: null,
        maxDeposit: 15000,
        maxMonthlyRent: 90,
      },
      minFloorSpace: 20,
      maxFloorSpace: 45,
      commutes: existing.commutes,
      hideTraps: true,
    });
  });

  it('tracks filters excluded from URL serialization as unrepresentedFilters for DOM fallback', () => {
    const criteria: SearchCriteria = {
      housingTypes: ['apartment'],
      deals: ['wolse'],
      budget: { maxSale: null, maxDeposit: 2000, maxMonthlyRent: 110 },
      minFloorSpace: 30,
      maxFloorSpace: 60,
      commutes: [],
      hideTraps: false,
    };

    const result = serializeCriteriaToUrl(criteria, BASE_MAP_URL, {
      supportedUrlFilters: ['housingTypes', 'deals'],
    });
    const parsedUrl = new URL(result.url);

    expect(parsedUrl.searchParams.get('realEstateTypes')).toBe('A01');
    expect(parsedUrl.searchParams.get('tradeTypes')).toBe('B2');
    expect(parsedUrl.searchParams.has('warrantyPrice')).toBe(false);
    expect(parsedUrl.searchParams.has('rentPrice')).toBe(false);
    expect(parsedUrl.searchParams.has('space')).toBe(false);
    expect(result.appliedViaUrl).toEqual(['housingTypes', 'deals']);
    expect(result.urlManagedFilters).toEqual(['housingTypes', 'deals']);
    expect(result.unrepresentedFilters).toEqual([
      'maxSale',
      'maxDeposit',
      'maxMonthlyRent',
      'minFloorSpace',
      'maxFloorSpace',
    ]);
  });
});
