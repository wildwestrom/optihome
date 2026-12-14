import type { Trap } from '../../shared/domain/trap';
import type { EvaluatedListing } from '../../shared/naverLand/listingEvaluator';
import type { ListingViewKind } from './domListingParser';

export const LISTING_STYLE_ELEMENT_ID = 'optihome-listing-styles';
export const BADGE_ROW_ATTR = 'data-optihome-badges';
export const BADGE_ROW_SELECTOR = `[${BADGE_ROW_ATTR}="true"]`;
export const LISTING_DIMMED_CLASS = 'optihome-listing-dimmed';
export const LISTING_HIDDEN_CLASS = 'optihome-listing-hidden';

export type BadgeKind = Trap | 'outOfZone';

interface BadgeSpec {
  readonly kind: BadgeKind;
  readonly label: string;
  readonly title: string;
}

const BADGE_SPECS: Record<BadgeKind, BadgeSpec> = {
  shortTerm: {
    kind: 'shortTerm',
    label: '단기임대',
    title: '단기임대 매물 의심 (계약기간 11개월 미만 또는 단기 키워드/저보증금)',
  },
  partialUnit: {
    kind: 'partialUnit',
    label: '부분임대',
    title: '부분임대/세대분리/쉐어하우스 의심 (키워드 또는 동일 단지 중위가 50% 미만)',
  },
  substandardFloor: {
    kind: 'substandardFloor',
    label: '지하/옥탑',
    title: '반지하·지하 또는 옥탑방 매물',
  },
  highMaintenanceFee: {
    kind: 'highMaintenanceFee',
    label: '고관리비',
    title: '관리비가 과도하게 높은 임대 매물 (30만원 이상 또는 월세의 30% 초과)',
  },
  outOfZone: {
    kind: 'outOfZone',
    label: '통근권 외',
    title: '필수 통근 조건(Isochrone) 영역 밖의 매물',
  },
};

const LISTING_DECORATION_CSS = `
.optihome-badge-row {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 6px;
  margin-bottom: 4px;
  align-items: center;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
}
.optihome-badge {
  display: inline-flex;
  align-items: center;
  padding: 2px 6px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  line-height: 1.3;
  letter-spacing: -0.01em;
  border: 1px solid transparent;
}
.optihome-badge--shortTerm {
  background: #fff7ed;
  color: #c2410c;
  border-color: #fdba74;
}
.optihome-badge--partialUnit {
  background: #f5f3ff;
  color: #6d28d9;
  border-color: #c4b5fd;
}
.optihome-badge--substandardFloor {
  background: #fef2f2;
  color: #b91c1c;
  border-color: #fca5a5;
}
.optihome-badge--highMaintenanceFee {
  background: #fff1f2;
  color: #be123c;
  border-color: #fda4af;
}
.optihome-badge--outOfZone {
  background: #f1f5f9;
  color: #334155;
  border-color: #94a3b8;
}
.${LISTING_DIMMED_CLASS} {
  opacity: 0.42 !important;
  filter: grayscale(0.45);
  transition: opacity 150ms ease;
}
.${LISTING_DIMMED_CLASS}:hover {
  opacity: 0.85 !important;
}
.${LISTING_HIDDEN_CLASS} {
  display: none !important;
}
`;

export function ensureListingStylesInjected(doc: Document): void {
  if (doc.getElementById(LISTING_STYLE_ELEMENT_ID)) {
    return;
  }
  const style = doc.createElement('style');
  style.id = LISTING_STYLE_ELEMENT_ID;
  style.textContent = LISTING_DECORATION_CSS;
  (doc.head ?? doc.documentElement)?.appendChild(style);
}

function collectBadgeKinds(evaluation: EvaluatedListing): BadgeKind[] {
  const kinds: BadgeKind[] = [...evaluation.traps];
  if (evaluation.reachability === 'outOfZone') {
    kinds.push('outOfZone');
  }
  return kinds;
}

export interface DecorateListingOptions {
  readonly hideTraps: boolean;
  readonly viewKind: ListingViewKind;
}

/**
 * Idempotently injects/updates inline warning badges and applies dimming or
 * hiding classes on a matched listing card or detail view.
 */
export function decorateListingElement(
  element: HTMLElement,
  evaluation: EvaluatedListing,
  options: DecorateListingOptions,
): void {
  const doc = element.ownerDocument;
  ensureListingStylesInjected(doc);

  const badgeKinds = collectBadgeKinds(evaluation);
  const signature = badgeKinds.join(',');

  element.setAttribute('data-optihome-traps', evaluation.traps.join(','));
  element.setAttribute('data-optihome-reachability', evaluation.reachability);

  const existingRow = element.querySelector<HTMLElement>(
    `:scope > ${BADGE_ROW_SELECTOR}`,
  );

  if (badgeKinds.length === 0) {
    existingRow?.remove();
  } else if (existingRow?.getAttribute('data-optihome-signature') !== signature) {
    const row = existingRow ?? doc.createElement('div');
    row.className = 'optihome-badge-row';
    row.setAttribute(BADGE_ROW_ATTR, 'true');
    row.setAttribute('data-optihome-signature', signature);
    row.textContent = '';

    for (const kind of badgeKinds) {
      const spec = BADGE_SPECS[kind];
      const badge = doc.createElement('span');
      badge.className = `optihome-badge optihome-badge--${kind}`;
      badge.setAttribute('data-optihome-badge-kind', kind);
      badge.title = spec.title;
      badge.textContent = spec.label;
      row.appendChild(badge);
    }

    if (!existingRow) {
      element.appendChild(row);
    }
  }

  if (options.viewKind === 'detail') {
    element.classList.remove(LISTING_HIDDEN_CLASS, LISTING_DIMMED_CLASS);
    return;
  }

  if (evaluation.isFlagged) {
    if (options.hideTraps) {
      element.classList.add(LISTING_HIDDEN_CLASS);
      element.classList.remove(LISTING_DIMMED_CLASS);
    } else {
      element.classList.add(LISTING_DIMMED_CLASS);
      element.classList.remove(LISTING_HIDDEN_CLASS);
    }
  } else {
    element.classList.remove(LISTING_DIMMED_CLASS, LISTING_HIDDEN_CLASS);
  }
}
