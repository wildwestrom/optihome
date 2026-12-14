import type { SearchCriteria } from '../../shared/domain/criteria';
import { DEALS, HOUSING_TYPES, type Deal, type HousingType } from '../../shared/domain/housing';
import type { FilterFieldKind } from '../../shared/naverLand/filterUrl';

export interface DomFallbackResult {
  readonly applied: FilterFieldKind[];
  readonly failed: FilterFieldKind[];
}

export interface DomFallbackOptions {
  /** Maximum milliseconds to wait for an async React/SPA popover to mount after clicking its trigger. */
  readonly popoverTimeoutMs?: number;
}

type PopoverGroup = 'housingTypes' | 'deals' | 'budget' | 'floorSpace';

const DEFAULT_POPOVER_TIMEOUT_MS = 250;

const POPOVER_TRIGGER_LABELS: Record<PopoverGroup, readonly string[]> = {
  housingTypes: ['매물유형', '부동산 유형', '매물 종류', '주거유형'],
  deals: ['거래방식', '거래유형'],
  budget: ['가격', '금액'],
  floorSpace: ['면적', '전용면적'],
};

const HOUSING_TYPE_LABELS: Record<HousingType, readonly string[]> = {
  apartment: ['아파트'],
  villa: ['빌라', '연립/다세대', '빌라/주택'],
  officetel: ['오피스텔'],
  house: ['단독/다가구', '단독', '다가구'],
};

const DEAL_LABELS: Record<Deal, readonly string[]> = {
  sale: ['매매'],
  jeonse: ['전세'],
  wolse: ['월세'],
};

interface NumericInputDescriptor {
  readonly names: readonly string[];
  readonly labels: readonly string[];
  readonly readValue: (criteria: SearchCriteria) => number | null;
}

interface DomFieldHandler {
  readonly group: PopoverGroup;
  readonly hasControl: (doc: Document) => boolean;
  readonly apply: (doc: Document, criteria: SearchCriteria) => boolean;
}

const APPLY_BUTTON_LABELS = ['적용', '확인', '검색'];

function normalizeText(value: string | null | undefined): string {
  return (value ?? '').replace(/\s+/g, ' ').trim();
}

function getAssociatedLabelText(doc: Document, element: HTMLElement): string {
  const wrappingLabel = element.closest('label');
  if (wrappingLabel) {
    return normalizeText(wrappingLabel.textContent);
  }
  if (element.id) {
    const linked = doc.querySelector<HTMLLabelElement>(`label[for="${element.id}"]`);
    if (linked) {
      return normalizeText(linked.textContent);
    }
  }
  return '';
}

function findButtonByLabels(
  root: ParentNode,
  labels: readonly string[],
  attrSelector?: string,
): HTMLElement | null {
  if (attrSelector) {
    const byAttr = root.querySelector<HTMLElement>(attrSelector);
    if (byAttr) {
      return byAttr;
    }
  }

  const doc = root instanceof Document ? root : root.ownerDocument ?? document;
  const candidates = root.querySelectorAll<HTMLElement>(
    'button, [role="button"], [role="checkbox"], [role="option"], input[type="checkbox"]',
  );
  for (const label of labels) {
    for (const candidate of candidates) {
      const text = normalizeText(candidate.textContent);
      const aria = normalizeText(candidate.getAttribute('aria-label'));
      const associatedLabel =
        candidate instanceof HTMLInputElement ? getAssociatedLabelText(doc, candidate) : '';
      if (text === label || aria === label || associatedLabel === label) {
        return candidate;
      }
    }
  }
  return null;
}

function isOptionSelected(element: HTMLElement): boolean {
  if (element instanceof HTMLInputElement && element.type === 'checkbox') {
    return element.checked;
  }
  if (element.getAttribute('aria-pressed') === 'true') {
    return true;
  }
  if (element.getAttribute('aria-checked') === 'true') {
    return true;
  }
  if (element.getAttribute('aria-selected') === 'true') {
    return true;
  }
  if (element.dataset.selected === 'true') {
    return true;
  }
  return false;
}

function findNumericInput(
  doc: Document,
  descriptor: NumericInputDescriptor,
): HTMLInputElement | null {
  for (const name of descriptor.names) {
    const byName = doc.querySelector<HTMLInputElement>(
      `input[name="${name}"], input[data-filter-field="${name}"]`,
    );
    if (byName) {
      return byName;
    }
  }

  const inputs = doc.querySelectorAll<HTMLInputElement>('input');
  for (const input of inputs) {
    const aria = normalizeText(input.getAttribute('aria-label'));
    const placeholder = normalizeText(input.getAttribute('placeholder'));
    const associatedLabel = getAssociatedLabelText(doc, input);

    for (const targetLabel of descriptor.labels) {
      if (
        aria === targetLabel ||
        placeholder === targetLabel ||
        associatedLabel.includes(targetLabel)
      ) {
        return input;
      }
    }
  }

  return null;
}

function setControlledInputValue(input: HTMLInputElement, value: string): void {
  const nativeSetter = Object.getOwnPropertyDescriptor(
    HTMLInputElement.prototype,
    'value',
  )?.set;
  if (nativeSetter) {
    nativeSetter.call(input, value);
  } else {
    input.value = value;
  }
  input.dispatchEvent(new Event('input', { bubbles: true }));
  input.dispatchEvent(new Event('change', { bubbles: true }));
}

function createToggleFieldHandler<T extends string>(
  group: PopoverGroup,
  allValues: readonly T[],
  labelsByValue: Record<T, readonly string[]>,
  readSelected: (criteria: SearchCriteria) => readonly T[],
): DomFieldHandler {
  return {
    group,
    hasControl: (doc) =>
      allValues.some((value) => findButtonByLabels(doc, labelsByValue[value]) !== null),
    apply: (doc, criteria) => {
      const selectedSet = new Set<T>(readSelected(criteria));
      let matchedAnyControl = false;

      for (const value of allValues) {
        const control = findButtonByLabels(doc, labelsByValue[value]);
        if (!control) {
          continue;
        }
        matchedAnyControl = true;
        const shouldBeSelected = selectedSet.has(value);
        if (isOptionSelected(control) !== shouldBeSelected) {
          control.click();
        }
      }

      return matchedAnyControl;
    },
  };
}

function createNumericFieldHandler(
  group: PopoverGroup,
  descriptor: NumericInputDescriptor,
): DomFieldHandler {
  return {
    group,
    hasControl: (doc) => findNumericInput(doc, descriptor) !== null,
    apply: (doc, criteria) => {
      const input = findNumericInput(doc, descriptor);
      if (!input) {
        return false;
      }
      const value = descriptor.readValue(criteria);
      setControlledInputValue(input, value === null ? '' : String(value));
      return true;
    },
  };
}

const DOM_FIELD_HANDLERS: Record<FilterFieldKind, DomFieldHandler> = {
  housingTypes: createToggleFieldHandler(
    'housingTypes',
    HOUSING_TYPES,
    HOUSING_TYPE_LABELS,
    (c) => c.housingTypes,
  ),
  deals: createToggleFieldHandler('deals', DEALS, DEAL_LABELS, (c) => c.deals),
  maxSale: createNumericFieldHandler('budget', {
    names: ['dealPriceMax', 'maxSale', 'priceMax'],
    labels: ['매매가 최대', '매매 최대', '최대 매매가'],
    readValue: (c) => c.budget.maxSale,
  }),
  maxDeposit: createNumericFieldHandler('budget', {
    names: ['warrantPriceMax', 'maxDeposit', 'depositMax'],
    labels: ['보증금 최대', '최대 보증금', '전세가 최대'],
    readValue: (c) => c.budget.maxDeposit,
  }),
  maxMonthlyRent: createNumericFieldHandler('budget', {
    names: ['rentPriceMax', 'maxMonthlyRent', 'monthlyRentMax'],
    labels: ['월세 최대', '최대 월세'],
    readValue: (c) => c.budget.maxMonthlyRent,
  }),
  minFloorSpace: createNumericFieldHandler('floorSpace', {
    names: ['spaceMin', 'areaMin', 'minFloorSpace'],
    labels: ['최소 면적', '면적 최소', '전용면적 최소'],
    readValue: (c) => c.minFloorSpace,
  }),
  maxFloorSpace: createNumericFieldHandler('floorSpace', {
    names: ['spaceMax', 'areaMax', 'maxFloorSpace'],
    labels: ['최대 면적', '면적 최대', '전용면적 최대'],
    readValue: (c) => c.maxFloorSpace,
  }),
};

function hasAnyControlForFields(
  doc: Document,
  fields: readonly FilterFieldKind[],
): boolean {
  return fields.some((field) => DOM_FIELD_HANDLERS[field].hasControl(doc));
}

function waitForControlsToMount(
  doc: Document,
  fields: readonly FilterFieldKind[],
  timeoutMs: number,
): Promise<void> {
  if (hasAnyControlForFields(doc, fields) || timeoutMs <= 0) {
    return Promise.resolve();
  }

  const root = doc.body ?? doc.documentElement;
  if (!root || typeof MutationObserver !== 'function') {
    return Promise.resolve();
  }

  return new Promise<void>((resolve) => {
    let settled = false;
    const finish = (): void => {
      if (settled) {
        return;
      }
      settled = true;
      observer.disconnect();
      clearTimeout(timer);
      resolve();
    };

    const observer = new MutationObserver(() => {
      if (hasAnyControlForFields(doc, fields)) {
        finish();
      }
    });

    const timer = setTimeout(finish, timeoutMs);
    observer.observe(root, { childList: true, subtree: true, attributes: true });
  });
}

async function ensurePopoverOpen(
  doc: Document,
  group: PopoverGroup,
  groupFields: readonly FilterFieldKind[],
  timeoutMs: number,
): Promise<void> {
  if (hasAnyControlForFields(doc, groupFields)) {
    return;
  }
  const trigger = findButtonByLabels(
    doc,
    POPOVER_TRIGGER_LABELS[group],
    `[data-filter-trigger="${group}"]`,
  );
  if (!trigger) {
    return;
  }
  trigger.click();
  await waitForControlsToMount(doc, groupFields, timeoutMs);
}

function clickPopoverApply(doc: Document): void {
  const dialog = doc.querySelector<HTMLElement>('[role="dialog"], [data-filter-popover]');
  const root: ParentNode = dialog ?? doc;
  const applyButton = findButtonByLabels(root, APPLY_BUTTON_LABELS, '[data-filter-apply]');
  if (applyButton) {
    applyButton.click();
  }
}

/**
 * Fallback DOM popover automation for `fin.land.naver.com/map` filter fields
 * that are not representable (or not retained) in the URL query string.
 */
export async function applyDomFilterFallback(
  doc: Document,
  criteria: SearchCriteria,
  fields: readonly FilterFieldKind[],
  options: DomFallbackOptions = {},
): Promise<DomFallbackResult> {
  if (fields.length === 0) {
    return { applied: [], failed: [] };
  }

  const timeoutMs = options.popoverTimeoutMs ?? DEFAULT_POPOVER_TIMEOUT_MS;
  const grouped = new Map<PopoverGroup, FilterFieldKind[]>();
  for (const field of fields) {
    const group = DOM_FIELD_HANDLERS[field].group;
    const list = grouped.get(group) ?? [];
    if (!list.includes(field)) {
      list.push(field);
      grouped.set(group, list);
    }
  }

  const appliedSet = new Set<FilterFieldKind>();
  const failedSet = new Set<FilterFieldKind>();

  for (const [group, groupFields] of grouped) {
    await ensurePopoverOpen(doc, group, groupFields, timeoutMs);
    let appliedInGroup = false;

    for (const field of groupFields) {
      if (DOM_FIELD_HANDLERS[field].apply(doc, criteria)) {
        appliedSet.add(field);
        appliedInGroup = true;
      } else {
        failedSet.add(field);
      }
    }

    if (appliedInGroup) {
      clickPopoverApply(doc);
    }
  }

  const applied: FilterFieldKind[] = [];
  const failed: FilterFieldKind[] = [];
  for (const field of fields) {
    if (appliedSet.has(field) && !applied.includes(field)) {
      applied.push(field);
    } else if (failedSet.has(field) && !failed.includes(field)) {
      failed.push(field);
    }
  }

  return { applied, failed };
}
