import type { Trap } from '../../shared/domain/trap';
import type { EvaluatedListing } from '../../shared/naverLand/listingEvaluator';
import type { ListingViewKind } from './domListingParser';

export const LISTING_STYLE_ELEMENT_ID = 'optihome-listing-styles';
export const BADGE_ROW_ATTR = 'data-optihome-badges';
export const BADGE_ROW_SELECTOR = `[${BADGE_ROW_ATTR}="true"]`;
export const LISTING_DIMMED_CLASS = 'optihome-listing-dimmed';
export const LISTING_HIDDEN_CLASS = 'optihome-listing-hidden';
export const LISTING_MARKER_FLAGGED_CLASS = 'optihome-marker-flagged';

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
    title: '필수 통근 도달 영역 밖의 매물',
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
  opacity: 0.88 !important;
}
.${LISTING_HIDDEN_CLASS} {
  display: none !important;
}
.optihome-badge-row--detail {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
  margin: 12px 16px 4px;
  padding: 10px 12px;
  border-radius: 10px;
  background: #fef2f2;
  border: 1px solid #fca5a5;
  color: #991b1b;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
}
.optihome-detail-banner-header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  width: 100%;
}
.optihome-detail-banner-title {
  font-size: 12px;
  font-weight: 700;
  color: #991b1b;
  margin-right: 2px;
}
.optihome-detail-banner-desc {
  margin: 0;
  font-size: 11px;
  line-height: 1.45;
  color: #7f1d1d;
}
.optihome-badge-row--marker {
  position: absolute;
  bottom: calc(100% + 3px);
  left: 0;
  margin: 0;
  display: flex;
  flex-wrap: nowrap;
  gap: 2px;
  white-space: nowrap;
  pointer-events: none;
  z-index: 2;
}
.optihome-badge-row--marker .optihome-badge {
  font-size: 10px;
  padding: 1px 5px;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.22);
}
.${LISTING_MARKER_FLAGGED_CLASS} {
  outline: 2px solid #ef4444 !important;
  outline-offset: -1px;
  border-radius: 6px;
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
 * hiding classes on a matched listing card, detail view, or map marker.
 */
export function decorateListingElement(
  element: HTMLElement,
  evaluation: EvaluatedListing,
  options: DecorateListingOptions,
): void {
  const doc = element.ownerDocument;
  ensureListingStylesInjected(doc);

  const badgeKinds = collectBadgeKinds(evaluation);
  const signature = `${options.viewKind}:${badgeKinds.join(',')}`;

  element.setAttribute('data-optihome-traps', evaluation.traps.join(','));
  element.setAttribute('data-optihome-reachability', evaluation.reachability);

  const existingRow = element.querySelector<HTMLElement>(
    `:scope > ${BADGE_ROW_SELECTOR}`,
  );

  if (badgeKinds.length === 0) {
    existingRow?.remove();
  } else if (existingRow?.getAttribute('data-optihome-signature') !== signature) {
    const row = existingRow ?? doc.createElement('div');
    row.className =
      options.viewKind === 'detail'
        ? 'optihome-badge-row optihome-badge-row--detail'
        : options.viewKind === 'marker'
          ? 'optihome-badge-row optihome-badge-row--marker'
          : 'optihome-badge-row';
    row.setAttribute(BADGE_ROW_ATTR, 'true');
    row.setAttribute('data-optihome-signature', signature);
    row.textContent = '';

    if (options.viewKind === 'detail') {
      const header = doc.createElement('div');
      header.className = 'optihome-detail-banner-header';

      const title = doc.createElement('span');
      title.className = 'optihome-detail-banner-title';
      title.textContent = '⚠ 주의 매물';
      header.appendChild(title);

      const descriptions: string[] = [];
      for (const kind of badgeKinds) {
        const spec = BADGE_SPECS[kind];
        const badge = doc.createElement('span');
        badge.className = `optihome-badge optihome-badge--${kind}`;
        badge.setAttribute('data-optihome-badge-kind', kind);
        badge.title = spec.title;
        badge.textContent = spec.label;
        header.appendChild(badge);
        descriptions.push(spec.title);
      }

      row.appendChild(header);

      const desc = doc.createElement('p');
      desc.className = 'optihome-detail-banner-desc';
      desc.textContent = descriptions.join(' · ');
      row.appendChild(desc);
    } else {
      for (let i = 0; i < badgeKinds.length; i += 1) {
        const kind = badgeKinds[i]!;
        const spec = BADGE_SPECS[kind];
        const badge = doc.createElement('span');
        badge.className = `optihome-badge optihome-badge--${kind}`;
        badge.setAttribute('data-optihome-badge-kind', kind);
        badge.title = spec.title;
        badge.textContent =
          options.viewKind === 'marker' && i === 0 ? `⚠ ${spec.label}` : spec.label;
        row.appendChild(badge);
      }
    }

    if (!existingRow) {
      if (options.viewKind === 'detail') {
        element.prepend(row);
      } else {
        element.appendChild(row);
      }
    }
  }

  if (options.viewKind === 'detail') {
    element.classList.remove(
      LISTING_HIDDEN_CLASS,
      LISTING_DIMMED_CLASS,
      LISTING_MARKER_FLAGGED_CLASS,
    );
    return;
  }

  if (evaluation.isFlagged) {
    if (options.hideTraps) {
      element.classList.add(LISTING_HIDDEN_CLASS);
      element.classList.remove(LISTING_DIMMED_CLASS, LISTING_MARKER_FLAGGED_CLASS);
    } else {
      element.classList.add(LISTING_DIMMED_CLASS);
      element.classList.remove(LISTING_HIDDEN_CLASS);
      if (options.viewKind === 'marker') {
        element.classList.add(LISTING_MARKER_FLAGGED_CLASS);
      }
    }
  } else {
    element.classList.remove(
      LISTING_DIMMED_CLASS,
      LISTING_HIDDEN_CLASS,
      LISTING_MARKER_FLAGGED_CLASS,
    );
  }
}
