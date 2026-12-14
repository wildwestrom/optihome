import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  emptyCommuteOverlayState,
  type CommuteOverlayState,
} from '../../shared/geo/isochrone';
import type { InterceptedListingRecord } from '../../shared/naverLand/listingPayload';
import { parseListingFromDomElement } from './domListingParser';
import {
  BADGE_ROW_SELECTOR,
  LISTING_DIMMED_CLASS,
  LISTING_HIDDEN_CLASS,
  LISTING_MARKER_FLAGGED_CLASS,
} from './listingBadgeDecorator';
import { createListingMonitor, type ListingMonitor } from './listingMonitor';

const REQUIRED_ZONE_OVERLAY: CommuteOverlayState = {
  requiredZone: {
    type: 'Polygon',
    coordinates: [
      [
        [127.0, 37.48],
        [127.08, 37.48],
        [127.08, 37.54],
        [127.0, 37.54],
        [127.0, 37.48],
      ],
    ],
  },
  requiredIntersectionEmpty: false,
  preferredOverlays: [],
  fitBounds: { south: 37.48, west: 127.0, north: 37.54, east: 127.08 },
};

function makeFetchRecord(
  articleId: string,
  overrides: Partial<Omit<InterceptedListingRecord, 'listing'>> & {
    listing?: Partial<InterceptedListingRecord['listing']>;
  } = {},
): InterceptedListingRecord {
  const { listing: listingOverrides, ...rest } = overrides;
  return {
    articleId,
    complexId: '102378',
    complexName: '헬리오시티',
    title: '헬리오시티',
    coordinates: { lat: 37.51, lng: 127.04 },
    floorKind: 'standard',
    floorInfo: '10/25',
    maintenanceFeeManwon: 10,
    hasShortTermKeyword: false,
    hasPartialUnitKeyword: false,
    rawDescription: '',
    source: 'fetch',
    ...rest,
    listing: {
      housingType: 'apartment',
      deal: 'wolse',
      amountManwon: 5000,
      monthlyRentManwon: 120,
      floorSpace: 84,
      locationId: 102378,
      leaseMonths: null,
      peerMedianEffective240: null,
      ...listingOverrides,
    },
  };
}

describe('parseListingFromDomElement (DOM fallback)', () => {
  it('extracts deal, deposit/rent, floorKind, maintenanceFee, and trap keywords from card text', () => {
    const card = document.createElement('div');
    card.setAttribute('data-article-no', '330011');
    card.textContent =
      '빌라 월세 200/50 · 30㎡ · 반지하/4층 · 관리비 16만원 · 단기임대 세대분리 부분임대';

    const parsed = parseListingFromDomElement(card, '330011');

    expect(parsed).not.toBeNull();
    expect(parsed!.articleId).toBe('330011');
    expect(parsed!.source).toBe('dom');
    expect(parsed!.coordinates).toBeNull();
    expect(parsed!.listing.housingType).toBe('villa');
    expect(parsed!.listing.deal).toBe('wolse');
    expect(parsed!.listing.amountManwon).toBe(200);
    expect(parsed!.listing.monthlyRentManwon).toBe(50);
    expect(parsed!.listing.floorSpace).toBe(30);
    expect(parsed!.floorKind).toBe('basement');
    expect(parsed!.maintenanceFeeManwon).toBe(16);
    expect(parsed!.hasShortTermKeyword).toBe(true);
    expect(parsed!.hasPartialUnitKeyword).toBe(true);
  });

  it('parses Korean eok-formatted jeonse and sale cards', () => {
    const card = document.createElement('div');
    card.innerHTML = `<a href="/articles/440022">아파트 전세 3억 5,000 · 84㎡ · 12/25층 · 관리비 30만원</a>`;

    const parsed = parseListingFromDomElement(card, '440022');
    expect(parsed).not.toBeNull();
    expect(parsed!.listing.deal).toBe('jeonse');
    expect(parsed!.listing.amountManwon).toBe(35000);
    expect(parsed!.listing.monthlyRentManwon).toBe(0);
    expect(parsed!.maintenanceFeeManwon).toBe(30);
  });
});

describe('createListingMonitor', () => {
  let monitor: ListingMonitor | undefined;

  beforeEach(() => {
    document.body.innerHTML = '';
    document.head.innerHTML = '';
  });

  afterEach(() => {
    monitor?.stop();
    monitor = undefined;
  });

  it('injects inline badges for all detected Traps and out-of-zone status on cards and detail views', () => {
    document.body.innerHTML = `
      <ul class="article-list">
        <li class="ArticleItem_item" data-article-no="1001">
          <a href="/articles/1001">월세 100/50 반지하</a>
        </li>
        <li class="ArticleItem_item" data-article-no="1002">
          <a href="/articles/1002">월세 5,000/120 정상매물</a>
        </li>
      </ul>
      <section class="ArticleDetail_panel" data-article-no="1001">
        <h2>상세정보</h2>
      </section>
    `;

    monitor = createListingMonitor({ doc: document });
    monitor.setCommuteOverlay(REQUIRED_ZONE_OVERLAY);
    monitor.ingestRecords([
      makeFetchRecord('1001', {
        coordinates: { lat: 37.65, lng: 127.25 }, // outside REQUIRED_ZONE_OVERLAY
        floorKind: 'basement',
        maintenanceFeeManwon: 18,
        hasShortTermKeyword: true,
        hasPartialUnitKeyword: true,
        listing: {
          deal: 'wolse',
          amountManwon: 100,
          monthlyRentManwon: 50,
        },
      }),
      makeFetchRecord('1002', {
        coordinates: { lat: 37.51, lng: 127.04 }, // inside REQUIRED_ZONE_OVERLAY
      }),
    ]);
    monitor.start();

    const flaggedCard = document.querySelector<HTMLElement>('li[data-article-no="1001"]')!;
    const cleanCard = document.querySelector<HTMLElement>('li[data-article-no="1002"]')!;
    const detailPanel = document.querySelector<HTMLElement>('section[data-article-no="1001"]')!;

    const cardBadges = Array.from(
      flaggedCard.querySelectorAll(`${BADGE_ROW_SELECTOR} [data-optihome-badge-kind]`),
    ).map((el) => el.getAttribute('data-optihome-badge-kind'));

    expect(cardBadges).toEqual([
      'shortTerm',
      'partialUnit',
      'substandardFloor',
      'highMaintenanceFee',
      'outOfZone',
    ]);
    expect(flaggedCard.classList.contains(LISTING_DIMMED_CLASS)).toBe(true);
    expect(flaggedCard.classList.contains(LISTING_HIDDEN_CLASS)).toBe(false);

    // Detail view also receives inline warning badges
    const detailBadges = Array.from(
      detailPanel.querySelectorAll(`${BADGE_ROW_SELECTOR} [data-optihome-badge-kind]`),
    ).map((el) => el.getAttribute('data-optihome-badge-kind'));
    expect(detailBadges).toEqual(cardBadges);

    // Clean, reachable card has no badges and is not dimmed
    expect(cleanCard.querySelector(BADGE_ROW_SELECTOR)).toBeNull();
    expect(cleanCard.classList.contains(LISTING_DIMMED_CLASS)).toBe(false);
    expect(cleanCard.classList.contains(LISTING_HIDDEN_CLASS)).toBe(false);
  });

  it('toggles hideTraps between dimming and hiding flagged cards immediately without hiding detail views', () => {
    document.body.innerHTML = `
      <div class="ArticleItem_item" data-article-no="2001">옥탑방</div>
      <div class="ArticleDetail_panel" data-article-no="2001">상세</div>
    `;

    monitor = createListingMonitor({ doc: document });
    monitor.ingestRecords([
      makeFetchRecord('2001', { floorKind: 'rooftop' }),
    ]);
    monitor.start();

    const card = document.querySelector<HTMLElement>('.ArticleItem_item')!;
    const detail = document.querySelector<HTMLElement>('.ArticleDetail_panel')!;

    expect(card.classList.contains(LISTING_DIMMED_CLASS)).toBe(true);
    expect(card.classList.contains(LISTING_HIDDEN_CLASS)).toBe(false);

    monitor.setHideTraps(true);
    expect(card.classList.contains(LISTING_HIDDEN_CLASS)).toBe(true);
    expect(card.classList.contains(LISTING_DIMMED_CLASS)).toBe(false);
    // Detail view stays visible so user can inspect warnings
    expect(detail.classList.contains(LISTING_HIDDEN_CLASS)).toBe(false);

    monitor.setHideTraps(false);
    expect(card.classList.contains(LISTING_DIMMED_CLASS)).toBe(true);
    expect(card.classList.contains(LISTING_HIDDEN_CLASS)).toBe(false);
  });

  it('re-applies badges and dimming automatically via MutationObserver when new cards load', async () => {
    const list = document.createElement('ul');
    list.className = 'article-list';
    document.body.appendChild(list);

    monitor = createListingMonitor({ doc: document });
    monitor.setHideTraps(true);
    monitor.start();

    // Simulate scrolling / loading a new card that relies on DOM fallback parsing
    const newCard = document.createElement('li');
    newCard.className = 'ArticleItem_item';
    newCard.setAttribute('data-article-no', '9001');
    newCard.textContent = '빌라 월세 300/60 · 반지하/3층 · 관리비 20만원';
    list.appendChild(newCard);

    await vi.waitFor(() => {
      expect(newCard.classList.contains(LISTING_HIDDEN_CLASS)).toBe(true);
    });

    const badgeKinds = Array.from(
      newCard.querySelectorAll(`${BADGE_ROW_SELECTOR} [data-optihome-badge-kind]`),
    ).map((el) => el.getAttribute('data-optihome-badge-kind'));
    expect(badgeKinds).toEqual(['substandardFloor', 'highMaintenanceFee']);

    // Clearing overlay and turning off hideTraps switches hidden -> dimmed
    monitor.setCommuteOverlay(emptyCommuteOverlayState());
    monitor.setHideTraps(false);
    expect(newCard.classList.contains(LISTING_DIMMED_CLASS)).toBe(true);
    expect(newCard.classList.contains(LISTING_HIDDEN_CLASS)).toBe(false);
  });

  it('prepends a trap warning banner on live #article_detail / ArticleMain panels and warns or hides map markers', () => {
    document.body.innerHTML = `
      <div id="article_detail">
        <div data-sentry-component="ArticleMain">
          <div class="dPF5fa_information">
            송정동 다가구 월세 2,000/50 단독/다가구 공급10평 (전용10) B1/2층
          </div>
        </div>
      </div>
      <div class="marker-root">
        <button
          type="button"
          data-nlog-area="map_marker.article"
          data-nlog-params='{"content_id":"2666710689","content_id_origin":"article_id"}'
          aria-pressed="true"
        >단독/다가구 10평 월 50만</button>
      </div>
      <div class="marker-root">
        <button
          type="button"
          data-nlog-area="map_marker.article"
          data-nlog-params='{"content_id":"2669999999","content_id_origin":"article_id"}'
          aria-pressed="false"
        >단독/다가구 10평 월 50만</button>
      </div>
    `;

    monitor = createListingMonitor({ doc: document });
    // Even if articleClusters previously loaded 2666710689 without floorInfo,
    // opening the detail panel enriches it with B1/2층 and warns BOTH detail & marker.
    monitor.ingestRecords([
      makeFetchRecord('2666710689', { floorInfo: null, floorKind: 'standard' }),
      makeFetchRecord('2669999999', { floorInfo: null, floorKind: 'standard' }),
    ]);
    monitor.start();

    const articleMain = document.querySelector<HTMLElement>('[data-sentry-component="ArticleMain"]')!;
    const trapMarker = document.querySelector<HTMLElement>('button[aria-pressed="true"]')!;
    const cleanMarker = document.querySelector<HTMLElement>('button[aria-pressed="false"]')!;

    // Detail view gets warning banner prepended as first child
    expect(articleMain.firstElementChild?.matches(BADGE_ROW_SELECTOR)).toBe(true);
    expect(articleMain.firstElementChild?.classList.contains('optihome-badge-row--detail')).toBe(
      true,
    );
    expect(
      articleMain.querySelector('[data-optihome-badge-kind="substandardFloor"]')?.textContent,
    ).toBe('지하/옥탑');

    // Map marker for the trap listing gets floating warning badge + dimmed + flagged outline
    expect(trapMarker.querySelector(`${BADGE_ROW_SELECTOR}.optihome-badge-row--marker`)).not.toBeNull();
    expect(trapMarker.classList.contains(LISTING_DIMMED_CLASS)).toBe(true);
    expect(trapMarker.classList.contains(LISTING_MARKER_FLAGGED_CLASS)).toBe(true);
    expect(trapMarker.classList.contains(LISTING_HIDDEN_CLASS)).toBe(false);

    // Clean map marker is untouched
    expect(cleanMarker.querySelector(BADGE_ROW_SELECTOR)).toBeNull();
    expect(cleanMarker.classList.contains(LISTING_DIMMED_CLASS)).toBe(false);

    // Toggling hideTraps hides the trap marker from the map while keeping detail visible
    monitor.setHideTraps(true);
    expect(trapMarker.classList.contains(LISTING_HIDDEN_CLASS)).toBe(true);
    expect(trapMarker.classList.contains(LISTING_DIMMED_CLASS)).toBe(false);
    expect(articleMain.classList.contains(LISTING_HIDDEN_CLASS)).toBe(false);
  });

  it('stays optimistic-clean while classifyTraps is pending, updates reactively on resolve, and caches by fingerprint', async () => {
    document.body.innerHTML = `
      <div class="list">
        <div class="ArticleItem" data-article-no="7001">오피스텔 월세 1000/80</div>
        <div class="ArticleItem" data-article-no="7002">오피스텔 월세 1000/80</div>
      </div>
    `;

    let resolveClassify!: (
      outcomes: Array<{
        articleId: string;
        floorKind?: 'standard' | 'basement' | 'rooftop';
        isShortTerm?: boolean;
        isPartialUnit?: boolean;
      }>,
    ) => void;
    const classifyTraps = vi.fn(
      () =>
        new Promise<
          Array<{
            articleId: string;
            floorKind?: 'standard' | 'basement' | 'rooftop';
            isShortTerm?: boolean;
            isPartialUnit?: boolean;
          }>
        >((resolve) => {
          resolveClassify = resolve;
        }),
    );

    monitor = createListingMonitor({ doc: document, classifyTraps });
    monitor.ingestRecords([
      makeFetchRecord('7001', {
        floorInfo: '저/4',
        floorKind: 'basement',
        rawDescription: '반지하 원룸, 역삼역 도보 5분',
      }),
      makeFetchRecord('7002', {
        floorInfo: '8/15',
        floorKind: 'standard',
        hasShortTermKeyword: true,
        hasPartialUnitKeyword: true,
        rawDescription: '단기 불가, 주방 분리형 원룸',
      }),
    ]);
    monitor.start();

    const card7001 = document.querySelector<HTMLElement>('[data-article-no="7001"]')!;
    const card7002 = document.querySelector<HTMLElement>('[data-article-no="7002"]')!;

    // Optimistic clean while classification is in flight
    expect(card7001.classList.contains(LISTING_DIMMED_CLASS)).toBe(false);
    expect(card7002.classList.contains(LISTING_DIMMED_CLASS)).toBe(false);
    expect(classifyTraps).toHaveBeenCalledTimes(1);

    // Resolve classifier: 7001 is genuine basement, 7002 is clean
    resolveClassify([
      { articleId: '7001', floorKind: 'basement' },
      { articleId: '7002', isShortTerm: false, isPartialUnit: false },
    ]);

    await vi.waitFor(() => {
      expect(card7001.classList.contains(LISTING_DIMMED_CLASS)).toBe(true);
    });
    expect(
      card7001.querySelector('[data-optihome-badge-kind="substandardFloor"]'),
    ).not.toBeNull();
    expect(card7002.classList.contains(LISTING_DIMMED_CLASS)).toBe(false);
    expect(card7002.querySelector(BADGE_ROW_SELECTOR)).toBeNull();

    // Re-ingesting identical records hits cache and does not re-call classifyTraps
    monitor.ingestRecords([
      makeFetchRecord('7001', {
        floorInfo: '저/4',
        floorKind: 'basement',
        rawDescription: '반지하 원룸, 역삼역 도보 5분',
      }),
    ]);
    expect(classifyTraps).toHaveBeenCalledTimes(1);
  });

  it('falls back to tightened deterministic signals when classifyTraps fails', async () => {
    document.body.innerHTML = `
      <div class="list">
        <div class="ArticleItem" data-article-no="8001">빌라 월세 500/40</div>
        <div class="ArticleItem" data-article-no="8002">오피스텔 월세 1000/80</div>
      </div>
    `;

    const classifyTraps = vi.fn().mockRejectedValue(new Error('network down'));
    monitor = createListingMonitor({ doc: document, classifyTraps });
    monitor.ingestRecords([
      makeFetchRecord('8001', {
        floorInfo: null,
        floorKind: 'basement',
        rawDescription: '반지하 원룸',
      }),
      makeFetchRecord('8002', {
        floorInfo: null,
        floorKind: 'standard',
        rawDescription: '지하철 2호선 역삼역 도보 3분 지하주차장',
      }),
    ]);
    monitor.start();

    const card8001 = document.querySelector<HTMLElement>('[data-article-no="8001"]')!;
    const card8002 = document.querySelector<HTMLElement>('[data-article-no="8002"]')!;

    await vi.waitFor(() => {
      expect(card8001.classList.contains(LISTING_DIMMED_CLASS)).toBe(true);
    });
    expect(card8002.classList.contains(LISTING_DIMMED_CLASS)).toBe(false);
  });
});
