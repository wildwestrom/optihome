import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createEmptySearchCriteria, type SearchCriteria } from '../../shared/domain/criteria';
import { applyDomFilterFallback } from './domFilterFallback';

describe('domFilterFallback', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
  });

  it('returns empty results without touching DOM when no fallback fields are requested', async () => {
    const result = await applyDomFilterFallback(document, createEmptySearchCriteria(), []);
    expect(result).toEqual({ applied: [], failed: [] });
  });

  it('waits for an asynchronously mounted filter popover, sets numeric inputs, and clicks apply', async () => {
    const appliedSnapshots: Record<string, string>[] = [];

    document.body.innerHTML = `
      <div id="filter-bar">
        <button type="button" id="open-price">가격</button>
        <button type="button" id="open-area">면적</button>
      </div>
      <div id="popover-root"></div>
    `;

    const popoverRoot = document.getElementById('popover-root')!;
    const openPriceBtn = document.getElementById('open-price')!;
    const openAreaBtn = document.getElementById('open-area')!;

    openPriceBtn.addEventListener('click', () => {
      // Simulate async React popover mounting on a subsequent tick.
      setTimeout(() => {
        popoverRoot.innerHTML = `
          <div role="dialog" aria-label="가격 필터">
            <label>보증금 최대 <input name="warrantPriceMax" type="number" value="" /></label>
            <label>월세 최대 <input name="rentPriceMax" type="number" value="" /></label>
            <button type="button" class="apply-btn">적용</button>
          </div>
        `;
        popoverRoot.querySelector('.apply-btn')!.addEventListener('click', () => {
          const depositInput = popoverRoot.querySelector<HTMLInputElement>(
            'input[name="warrantPriceMax"]',
          )!;
          const rentInput = popoverRoot.querySelector<HTMLInputElement>(
            'input[name="rentPriceMax"]',
          )!;
          appliedSnapshots.push({
            warrantPriceMax: depositInput.value,
            rentPriceMax: rentInput.value,
          });
        });
      }, 10);
    });

    openAreaBtn.addEventListener('click', () => {
      setTimeout(() => {
        popoverRoot.innerHTML = `
          <div role="dialog" aria-label="면적 필터">
            <input aria-label="최소 면적" type="number" value="" />
            <input aria-label="최대 면적" type="number" value="" />
            <button type="button" class="apply-btn">적용</button>
          </div>
        `;
        popoverRoot.querySelector('.apply-btn')!.addEventListener('click', () => {
          const minInput = popoverRoot.querySelector<HTMLInputElement>(
            'input[aria-label="최소 면적"]',
          )!;
          const maxInput = popoverRoot.querySelector<HTMLInputElement>(
            'input[aria-label="최대 면적"]',
          )!;
          appliedSnapshots.push({
            spaceMin: minInput.value,
            spaceMax: maxInput.value,
          });
        });
      }, 10);
    });

    const criteria: SearchCriteria = {
      ...createEmptySearchCriteria(),
      budget: { maxSale: null, maxDeposit: 20000, maxMonthlyRent: 95 },
      minFloorSpace: 33,
      maxFloorSpace: 66,
    };

    const result = await applyDomFilterFallback(document, criteria, [
      'maxDeposit',
      'maxMonthlyRent',
      'minFloorSpace',
      'maxFloorSpace',
    ]);

    expect(result).toEqual({
      applied: ['maxDeposit', 'maxMonthlyRent', 'minFloorSpace', 'maxFloorSpace'],
      failed: [],
    });
    expect(appliedSnapshots).toEqual([
      { warrantPriceMax: '20000', rentPriceMax: '95' },
      { spaceMin: '33', spaceMax: '66' },
    ]);
  });

  it('toggles housingType and deal buttons to match desired state without unchecking already active options', async () => {
    const clicks: string[] = [];

    document.body.innerHTML = `
      <div role="dialog">
        <button type="button" aria-pressed="true">아파트</button>
        <button type="button" aria-pressed="false">빌라</button>
        <button type="button" aria-pressed="true">오피스텔</button>
        <button type="button" aria-pressed="false">단독/다가구</button>
        <button type="button" aria-pressed="false">매매</button>
        <button type="button" aria-pressed="true">전세</button>
        <button type="button" aria-pressed="false">월세</button>
        <button type="button">적용</button>
      </div>
    `;

    for (const button of document.querySelectorAll('button')) {
      button.addEventListener('click', () => {
        const label = button.textContent?.trim() ?? '';
        clicks.push(label);
        if (button.hasAttribute('aria-pressed')) {
          const current = button.getAttribute('aria-pressed') === 'true';
          button.setAttribute('aria-pressed', String(!current));
        }
      });
    }

    const criteria: SearchCriteria = {
      ...createEmptySearchCriteria(),
      housingTypes: ['apartment', 'villa'],
      deals: ['jeonse', 'wolse'],
    };

    const result = await applyDomFilterFallback(document, criteria, ['housingTypes', 'deals']);

    expect(result).toEqual({
      applied: ['housingTypes', 'deals'],
      failed: [],
    });
    expect(clicks).toContain('빌라');
    expect(clicks).toContain('오피스텔');
    expect(clicks).toContain('월세');
    expect(clicks).not.toContain('아파트');
    expect(clicks).not.toContain('전세');
    expect(clicks).not.toContain('매매');
  });

  it('supports native checkbox inputs labeled by wrapping <label> elements', async () => {
    document.body.innerHTML = `
      <div role="dialog">
        <label><input type="checkbox" id="cb-apt" checked /> 아파트</label>
        <label><input type="checkbox" id="cb-villa" /> 빌라</label>
        <label><input type="checkbox" id="cb-sale" checked /> 매매</label>
        <label><input type="checkbox" id="cb-jeonse" /> 전세</label>
        <button type="button">적용</button>
      </div>
    `;

    const criteria: SearchCriteria = {
      ...createEmptySearchCriteria(),
      housingTypes: ['villa'],
      deals: ['jeonse'],
    };

    const result = await applyDomFilterFallback(document, criteria, ['housingTypes', 'deals']);

    expect(result).toEqual({
      applied: ['housingTypes', 'deals'],
      failed: [],
    });
    expect((document.getElementById('cb-apt') as HTMLInputElement).checked).toBe(false);
    expect((document.getElementById('cb-villa') as HTMLInputElement).checked).toBe(true);
    expect((document.getElementById('cb-sale') as HTMLInputElement).checked).toBe(false);
    expect((document.getElementById('cb-jeonse') as HTMLInputElement).checked).toBe(true);
  });

  it('reports missing DOM controls in failed without throwing', async () => {
    const onError = vi.fn();
    document.body.innerHTML = '<div id="empty-page"></div>';

    const criteria: SearchCriteria = {
      ...createEmptySearchCriteria(),
      budget: { maxSale: 70000, maxDeposit: null, maxMonthlyRent: null },
      minFloorSpace: 40,
    };

    const result = await applyDomFilterFallback(
      document,
      criteria,
      ['maxSale', 'minFloorSpace'],
      { popoverTimeoutMs: 10 },
    );

    expect(onError).not.toHaveBeenCalled();
    expect(result).toEqual({
      applied: [],
      failed: ['maxSale', 'minFloorSpace'],
    });
  });
});
