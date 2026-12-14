import type { Deal } from '../../shared/domain/housing';
import type { InterceptedListingRecord } from '../../shared/naverLand/listingPayload';
import {
  classifyFloorKind,
  detectPartialUnitKeyword,
  detectShortTermKeyword,
  mapNaverHousingType,
  parseFloorSpaceSqm,
  parseKoreanPriceManwon,
  parseLeaseMonths,
  parseMaintenanceFeeManwon,
} from '../../shared/naverLand/listingSignals';
import { SHADOW_HOST_ID } from '../shadowHost';
import { BADGE_ROW_SELECTOR } from './listingBadgeDecorator';

const SHADOW_HOST_SELECTOR = `#${SHADOW_HOST_ID}`;

export type ListingViewKind = 'card' | 'detail';

export interface MatchedListingElement {
  readonly element: HTMLElement;
  readonly articleId: string | null;
  readonly viewKind: ListingViewKind;
}

const ARTICLE_ID_ATTRS = [
  'data-article-no',
  'data-article-id',
  'data-atcl-no',
] as const;

const ARTICLE_URL_ID_PATTERNS = [
  /\/articles\/(\d+)/i,
  /[?&](?:articleNo|articleId|atclNo)=(\d+)/i,
];

const DETAIL_SELECTORS = [
  '[class*="ArticleDetail"]',
  '[class*="article_detail"]',
  '[class*="detail_panel"]',
  '[class*="DetailPanel"]',
  '[data-testid*="article-detail"]',
];

const CARD_SELECTORS = [
  '[data-article-no]',
  '[data-article-id]',
  '[data-atcl-no]',
  '[class*="ArticleItem"]',
  '[class*="article_item"]',
  '[class*="item_inner"]',
  'a[href*="/articles/"]',
];

const WOLSE_PRICE_PATTERN =
  /(?:월세|단기\s*임대?)\s*([0-9억만,.\s]+?)\s*\/\s*([0-9,]+)/i;
const SINGLE_PRICE_PATTERN =
  /(전세|매매)\s*([0-9억만,.\s]+?)(?=$|[^\d억만,.\s])/i;

function isDetailElement(el: Element): boolean {
  return DETAIL_SELECTORS.some((selector) => el.matches(selector));
}

export function extractArticleIdFromElement(element: Element): string | null {
  for (const attr of ARTICLE_ID_ATTRS) {
    const val = element.getAttribute(attr)?.trim();
    if (val) {
      return val;
    }
  }

  const anchor =
    element.tagName === 'A'
      ? (element as HTMLAnchorElement)
      : element.querySelector<HTMLAnchorElement>('a[href*="/articles/"], a[href*="articleNo="], a[href*="articleId="]');

  const href = anchor?.getAttribute('href') ?? '';
  for (const pattern of ARTICLE_URL_ID_PATTERNS) {
    const match = pattern.exec(href);
    if (match?.[1]) {
      return match[1];
    }
  }

  return null;
}

function resolveContainerElement(el: HTMLElement): HTMLElement {
  if (el.tagName === 'A') {
    const cardParent = el.closest<HTMLElement>(
      'li, article, [data-article-no], [data-article-id], [data-atcl-no], [class*="ArticleItem"], [class*="item_inner"]',
    );
    if (cardParent) {
      return cardParent;
    }
  }
  return el;
}

/**
 * Finds listing cards and detail views on `fin.land.naver.com`, deduplicating
 * nested matches so each visual card/panel is decorated once.
 */
export function findListingElements(root: Document | Element): MatchedListingElement[] {
  const seen = new Set<HTMLElement>();
  const results: MatchedListingElement[] = [];

  const detailMatches = root.querySelectorAll<HTMLElement>(DETAIL_SELECTORS.join(','));
  for (const el of detailMatches) {
    if (el.closest(SHADOW_HOST_SELECTOR) || seen.has(el)) {
      continue;
    }
    seen.add(el);
    results.push({
      element: el,
      articleId: extractArticleIdFromElement(el),
      viewKind: 'detail',
    });
  }

  const cardMatches = root.querySelectorAll<HTMLElement>(CARD_SELECTORS.join(','));
  for (const rawEl of cardMatches) {
    if (rawEl.closest(SHADOW_HOST_SELECTOR)) {
      continue;
    }
    const el = resolveContainerElement(rawEl);
    if (seen.has(el)) {
      continue;
    }
    if (isDetailElement(el)) {
      continue;
    }
    // Skip if an ancestor is already tracked as a card
    let ancestor: HTMLElement | null = el.parentElement;
    let nestedInsideCard = false;
    while (ancestor) {
      if (seen.has(ancestor) && !isDetailElement(ancestor)) {
        nestedInsideCard = true;
        break;
      }
      ancestor = ancestor.parentElement;
    }
    if (nestedInsideCard) {
      continue;
    }

    seen.add(el);
    results.push({
      element: el,
      articleId: extractArticleIdFromElement(el),
      viewKind: 'card',
    });
  }

  return results;
}

function hashTextId(text: string): string {
  let hash = 0;
  for (let i = 0; i < text.length; i += 1) {
    hash = (hash * 31 + text.charCodeAt(i)) >>> 0;
  }
  return `dom-${hash.toString(36)}`;
}

function extractDomTextWithoutBadges(element: HTMLElement): string {
  const clone = element.cloneNode(true) as HTMLElement;
  for (const badgeRow of clone.querySelectorAll(BADGE_ROW_SELECTOR)) {
    badgeRow.remove();
  }
  return (clone.textContent ?? '').replace(/\s+/g, ' ').trim();
}

/**
 * Parses a listing card or detail panel's visible text into an
 * `InterceptedListingRecord` (`source: 'dom'`) as a fallback when passive
 * `fetch` interception has not captured that `articleId`.
 */
export function parseListingFromDomElement(
  element: HTMLElement,
  explicitArticleId?: string | null,
): InterceptedListingRecord | null {
  const text = extractDomTextWithoutBadges(element);
  if (!text) {
    return null;
  }

  let deal: Deal | null = null;
  let amountManwon = 0;
  let monthlyRentManwon = 0;
  let shortTermFromDeal = false;

  const wolseMatch = WOLSE_PRICE_PATTERN.exec(text);
  if (wolseMatch) {
    deal = 'wolse';
    amountManwon = parseKoreanPriceManwon(wolseMatch[1]) ?? 0;
    monthlyRentManwon = parseKoreanPriceManwon(wolseMatch[2]) ?? 0;
    shortTermFromDeal = /단기/.test(wolseMatch[0]);
  } else {
    const singleMatch = SINGLE_PRICE_PATTERN.exec(text);
    if (singleMatch?.[1]) {
      deal = singleMatch[1] === '전세' ? 'jeonse' : 'sale';
      amountManwon = parseKoreanPriceManwon(singleMatch[2]) ?? 0;
      monthlyRentManwon = 0;
    } else if (/단기\s*임대/.test(text)) {
      deal = 'wolse';
      shortTermFromDeal = true;
    } else if (/월세/.test(text)) {
      deal = 'wolse';
    } else if (/전세/.test(text)) {
      deal = 'jeonse';
    } else if (/매매/.test(text)) {
      deal = 'sale';
    }
  }

  const floorKind = classifyFloorKind(null, text);
  const maintenanceFeeManwon = parseMaintenanceFeeManwon(text);
  const hasShortTermKeyword = shortTermFromDeal || detectShortTermKeyword(text);
  const hasPartialUnitKeyword = detectPartialUnitKeyword(text);

  // If we found neither a deal type nor any trap signal, this DOM element is not a recognizable listing
  if (
    !deal &&
    floorKind === 'standard' &&
    maintenanceFeeManwon === null &&
    !hasShortTermKeyword &&
    !hasPartialUnitKeyword
  ) {
    return null;
  }

  const articleId =
    explicitArticleId ?? extractArticleIdFromElement(element) ?? hashTextId(text);
  const housingType = mapNaverHousingType(text) ?? 'apartment';
  const floorSpace = parseFloorSpaceSqm(text);
  const leaseMonths = parseLeaseMonths(text);

  return {
    articleId,
    complexId: null,
    complexName: null,
    title: null,
    coordinates: null,
    listing: {
      housingType,
      deal: deal ?? 'wolse',
      amountManwon,
      monthlyRentManwon,
      floorSpace,
      locationId: 0,
      leaseMonths,
      peerMedianEffective240: null,
    },
    floorKind,
    floorInfo: null,
    maintenanceFeeManwon,
    hasShortTermKeyword,
    hasPartialUnitKeyword,
    rawDescription: text,
    source: 'dom',
  };
}
