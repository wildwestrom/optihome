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

export type ListingViewKind = 'card' | 'detail' | 'marker';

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
  '[data-sentry-component="ArticleMain"]',
  '#article_detail',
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

const MARKER_SELECTORS = [
  'button[data-nlog-area="map_marker.article"]',
  '[data-sentry-source-file="ArticleMarker.tsx"]',
];

const WOLSE_PRICE_PATTERN =
  /(?:월세|단기\s*임대?)\s*([0-9억만,.\s]+?)\s*\/\s*([0-9,]+)/i;
const SINGLE_PRICE_PATTERN =
  /(전세|매매)\s*([0-9억만,.\s]+?)(?=$|[^\d억만,.\s])/i;

function isDetailElement(el: Element): boolean {
  return DETAIL_SELECTORS.some((selector) => el.matches(selector));
}

function isMarkerElement(el: Element): boolean {
  return MARKER_SELECTORS.some((selector) => el.matches(selector));
}

function extractArticleIdFromNlogParams(element: Element): string | null {
  const raw = element.getAttribute('data-nlog-params');
  if (!raw) {
    return null;
  }
  try {
    const parsed = JSON.parse(raw) as Record<string, unknown>;
    const contentId = parsed?.content_id;
    const origin = parsed?.content_id_origin;
    if (
      (typeof contentId === 'string' || typeof contentId === 'number') &&
      (origin === 'article_id' || /^\d{6,}$/.test(String(contentId)))
    ) {
      return String(contentId).trim();
    }
  } catch {
    const match = /"content_id"\s*:\s*"?(\d+)"?/.exec(raw);
    if (match?.[1]) {
      return match[1];
    }
  }
  return null;
}

export function extractArticleIdFromElement(element: Element): string | null {
  for (const attr of ARTICLE_ID_ATTRS) {
    const val = element.getAttribute(attr)?.trim();
    if (val) {
      return val;
    }
  }

  const fromNlog = extractArticleIdFromNlogParams(element);
  if (fromNlog) {
    return fromNlog;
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

function extractActiveDetailArticleId(root: Document | Element): string | null {
  const pressedMarker = root.querySelector(
    'button[data-nlog-area="map_marker.article"][aria-pressed="true"]',
  );
  if (pressedMarker) {
    const id = extractArticleIdFromElement(pressedMarker);
    if (id) {
      return id;
    }
  }

  const doc = root instanceof Document ? root : root.ownerDocument;
  const href = doc?.location?.href ?? '';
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
 * Finds listing cards, detail views, and individual map markers on
 * `fin.land.naver.com`, deduplicating nested matches so each visual element is
 * decorated once.
 */
export function findListingElements(root: Document | Element): MatchedListingElement[] {
  const seen = new Set<HTMLElement>();
  const results: MatchedListingElement[] = [];

  const detailMatches = Array.from(
    root.querySelectorAll<HTMLElement>(DETAIL_SELECTORS.join(',')),
  );
  for (const el of detailMatches) {
    if (el.closest(SHADOW_HOST_SELECTOR) || seen.has(el)) {
      continue;
    }
    // Prefer the inner ArticleMain container over the outer #article_detail scroller
    if (
      el.id === 'article_detail' &&
      el.querySelector('[data-sentry-component="ArticleMain"]')
    ) {
      continue;
    }
    // Skip if already nested inside a matched detail element
    let ancestor: HTMLElement | null = el.parentElement;
    let nestedInsideDetail = false;
    while (ancestor) {
      if (seen.has(ancestor) && isDetailElement(ancestor)) {
        nestedInsideDetail = true;
        break;
      }
      ancestor = ancestor.parentElement;
    }
    if (nestedInsideDetail) {
      continue;
    }

    seen.add(el);
    results.push({
      element: el,
      articleId: extractArticleIdFromElement(el) ?? extractActiveDetailArticleId(root),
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
    if (isDetailElement(el) || isMarkerElement(el)) {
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

  const markerMatches = root.querySelectorAll<HTMLElement>(MARKER_SELECTORS.join(','));
  for (const el of markerMatches) {
    if (el.closest(SHADOW_HOST_SELECTOR) || seen.has(el)) {
      continue;
    }
    seen.add(el);
    results.push({
      element: el,
      articleId: extractArticleIdFromElement(el),
      viewKind: 'marker',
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

const DOM_FLOOR_RATIO_PATTERN =
  /(?:^|[^A-Za-z0-9])(B\d+\/\d+층?|반지하\/\d+층?|지하\s*\d+층?\/\d+층?|지층\/\d+층?|옥탑방?\/\d+층?|[1-9]\d*\/\d+층|[중고저]\/\d+층?)/i;

function extractStructuredFloorFromDomText(text: string): string | null {
  const match = DOM_FLOOR_RATIO_PATTERN.exec(text);
  return match?.[1]?.trim() ?? null;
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

  const floorInfo = extractStructuredFloorFromDomText(text);
  const floorKind = classifyFloorKind(floorInfo, text);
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
    floorInfo,
    maintenanceFeeManwon,
    isShortTermDealCode: shortTermFromDeal,
    hasShortTermKeyword,
    hasPartialUnitKeyword,
    rawDescription: text,
    source: 'dom',
  };
}
