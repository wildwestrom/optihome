import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createCommuteConstraint } from '../../shared/domain/commute';
import { createEmptySearchCriteria, type SearchCriteria } from '../../shared/domain/criteria';
import type { BridgeNavigateFilterUrlResult } from '../../shared/messaging/protocol';
import { createNaverLandFilterController } from './filterController';

describe('NaverLandFilterController', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
  });

  it('applies criteria URL-first via MAIN-world soft navigation without touching DOM when all filters fit in URL', async () => {
    let href = 'https://fin.land.naver.com/map?center=37.5-127.0&zoom=15';
    const navigateFilterUrl = vi.fn(
      async (url: string): Promise<BridgeNavigateFilterUrlResult> => {
        href = url;
        return { ok: true, strategy: 'next-router', href };
      },
    );

    const controller = createNaverLandFilterController({
      getHref: () => href,
      doc: document,
      bridgeClient: { navigateFilterUrl },
    });

    const criteria: SearchCriteria = {
      housingTypes: ['apartment', 'officetel'],
      deals: ['jeonse'],
      budget: { maxSale: null, maxDeposit: 45000, maxMonthlyRent: null },
      minFloorSpace: 40,
      maxFloorSpace: 85,
      commutes: [],
      hideTraps: false,
    };

    const result = await controller.applyCriteria(criteria);

    expect(navigateFilterUrl).toHaveBeenCalledTimes(1);
    expect(result.urlChanged).toBe(true);
    expect(result.navigationStrategy).toBe('next-router');
    expect(result.appliedViaUrl).toEqual([
      'housingTypes',
      'deals',
      'maxDeposit',
      'minFloorSpace',
      'maxFloorSpace',
    ]);
    expect(result.appliedViaDom).toEqual([]);
    expect(result.failedDomFilters).toEqual([]);
    expect(result.url).toContain('realEstateTypes=A01-A02');
    expect(result.url).toContain('tradeTypes=B1');
    expect(result.url).toContain('warrantyPrice=0-450000000');
    expect(result.url).toContain('space=40-85');
    expect(result.url).toContain('exclusiveSpaceMode=true');
  });

  it('falls back to DOM popover automation for filters excluded from URL representation', async () => {
    let href = 'https://fin.land.naver.com/map?center=37.5-127.0';
    const navigateFilterUrl = vi.fn(
      async (url: string): Promise<BridgeNavigateFilterUrlResult> => {
        href = url;
        return { ok: true, strategy: 'history-popstate', href };
      },
    );

    document.body.innerHTML = `
      <div role="dialog">
        <input name="rentPriceMax" type="number" value="" />
        <input name="spaceMin" type="number" value="" />
        <button type="button" id="apply-btn">적용</button>
      </div>
    `;
    const applyClicked = vi.fn();
    document.getElementById('apply-btn')!.addEventListener('click', applyClicked);

    const controller = createNaverLandFilterController({
      getHref: () => href,
      doc: document,
      bridgeClient: { navigateFilterUrl },
      supportedUrlFilters: [
        'housingTypes',
        'deals',
        'maxSale',
        'maxDeposit',
        'maxFloorSpace',
      ],
    });

    const criteria: SearchCriteria = {
      housingTypes: ['villa'],
      deals: ['wolse'],
      budget: { maxSale: null, maxDeposit: 2000, maxMonthlyRent: 85 },
      minFloorSpace: 25,
      maxFloorSpace: null,
      commutes: [],
      hideTraps: false,
    };

    const result = await controller.applyCriteria(criteria);

    expect(result.appliedViaUrl).toEqual(['housingTypes', 'deals', 'maxDeposit']);
    expect(result.appliedViaDom).toEqual(['maxMonthlyRent', 'minFloorSpace']);
    expect(result.failedDomFilters).toEqual([]);
    expect(
      document.querySelector<HTMLInputElement>('input[name="rentPriceMax"]')!.value,
    ).toBe('85');
    expect(
      document.querySelector<HTMLInputElement>('input[name="spaceMin"]')!.value,
    ).toBe('25');
    expect(applyClicked).toHaveBeenCalled();
  });

  it('falls back to DOM popover when the SPA router strips a query param after navigation', async () => {
    let href = 'https://fin.land.naver.com/map?center=37.5-127.0';
    const navigateFilterUrl = vi.fn(
      async (url: string): Promise<BridgeNavigateFilterUrlResult> => {
        // Simulate Naver Land SPA stripping space during route handling.
        const stripped = new URL(url);
        stripped.searchParams.delete('space');
        href = stripped.toString();
        return { ok: true, strategy: 'next-router', href };
      },
    );

    document.body.innerHTML = `
      <div role="dialog">
        <input name="spaceMin" type="number" value="" />
        <button type="button">적용</button>
      </div>
    `;

    const controller = createNaverLandFilterController({
      getHref: () => href,
      doc: document,
      bridgeClient: { navigateFilterUrl },
    });

    const criteria: SearchCriteria = {
      ...createEmptySearchCriteria(),
      housingTypes: ['apartment'],
      minFloorSpace: 59,
    };

    const result = await controller.applyCriteria(criteria);

    expect(result.appliedViaUrl).toEqual(['housingTypes']);
    expect(result.appliedViaDom).toEqual(['minFloorSpace']);
    expect(
      document.querySelector<HTMLInputElement>('input[name="spaceMin"]')!.value,
    ).toBe('59');
  });

  it('clears DOM controls via fallback when an excluded filter is cleared or SPA retains a cleared param', async () => {
    let href = 'https://fin.land.naver.com/map?center=37.5-127.0&spaceMin=40';
    const navigateFilterUrl = vi.fn(
      async (): Promise<BridgeNavigateFilterUrlResult> => {
        // Simulate SPA refusing to clear spaceMin from URL.
        return { ok: true, strategy: 'next-router', href };
      },
    );

    document.body.innerHTML = `
      <div role="dialog">
        <input name="rentPriceMax" type="number" value="120" />
        <input name="spaceMin" type="number" value="40" />
        <button type="button">적용</button>
      </div>
    `;

    const controller = createNaverLandFilterController({
      getHref: () => href,
      doc: document,
      bridgeClient: { navigateFilterUrl },
      supportedUrlFilters: [
        'housingTypes',
        'deals',
        'maxSale',
        'maxDeposit',
        'minFloorSpace',
        'maxFloorSpace',
      ],
    });

    const clearedCriteria = createEmptySearchCriteria();
    const result = await controller.applyCriteria(clearedCriteria);

    expect(result.appliedViaDom).toEqual(['maxMonthlyRent', 'minFloorSpace']);
    expect(
      document.querySelector<HTMLInputElement>('input[name="rentPriceMax"]')!.value,
    ).toBe('');
    expect(
      document.querySelector<HTMLInputElement>('input[name="spaceMin"]')!.value,
    ).toBe('');
  });

  it('reads manual URL filter edits back into SearchCriteria while preserving commutes and hideTraps', () => {
    const href =
      'https://fin.land.naver.com/map?center=37.5-127.0&realEstateTypes=C02-C03&tradeTypes=A1&dealPriceMax=65000&spaceMax=99';

    const controller = createNaverLandFilterController({
      getHref: () => href,
      doc: document,
      bridgeClient: { navigateFilterUrl: vi.fn() },
    });

    const existing: SearchCriteria = {
      housingTypes: ['apartment'],
      deals: ['jeonse'],
      budget: { maxSale: null, maxDeposit: 30000, maxMonthlyRent: null },
      minFloorSpace: 30,
      maxFloorSpace: null,
      commutes: [
        createCommuteConstraint({
          label: '판교역',
          maxTravelMinutes: 40,
          priority: 'preferred',
        }),
      ],
      hideTraps: true,
    };

    const synced = controller.readCriteriaFromUrl(existing);

    expect(synced).toEqual({
      housingTypes: ['villa', 'house'],
      deals: ['sale'],
      budget: { maxSale: 65000, maxDeposit: null, maxMonthlyRent: null },
      minFloorSpace: null,
      maxFloorSpace: 99,
      commutes: existing.commutes,
      hideTraps: true,
    });
  });
});
