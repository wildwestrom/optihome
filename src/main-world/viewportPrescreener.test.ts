import { afterEach, describe, expect, it, vi } from 'vitest';
import type { InterceptedListingRecord } from '../shared/naverLand/listingPayload';
import {
  createViewportPrescreener,
  parseViewportQueryBody,
  type ViewportQueryPayload,
} from './viewportPrescreener';

const SAMPLE_QUERY: ViewportQueryPayload = {
  filter: { tradeTypes: ['B2'], realEstateTypes: ['C03'] },
  boundingBox: { left: 127.06, right: 127.11, top: 37.57, bottom: 37.54 },
  precision: 15,
  userChannelType: 'PC',
};

function makePageResponse(
  articleNumber: string,
  floorInfo: string,
  opts: { hasNextPage: boolean; seed?: string; lastInfo?: unknown[] },
): Response {
  return new Response(
    JSON.stringify({
      isSuccess: true,
      result: {
        seed: opts.seed ?? 'seed-1',
        lastInfo: opts.lastInfo ?? [1, 100, articleNumber],
        hasNextPage: opts.hasNextPage,
        totalCount: 40,
        list: [
          {
            representativeArticleInfo: {
              articleNumber,
              articleName: '다가구',
              tradeType: 'B2',
              realEstateType: 'C03',
              articleDetail: { floorInfo },
              priceInfo: { warrantyPrice: 20000000, rentPrice: 500000 },
              address: { coordinates: { xCoordinate: 127.07, yCoordinate: 37.55 } },
            },
          },
        ],
      },
    }),
    { status: 200, headers: { 'content-type': 'application/json' } },
  );
}

describe('parseViewportQueryBody', () => {
  it('parses valid filter + boundingBox JSON strings and rejects unrelated bodies', () => {
    expect(parseViewportQueryBody(JSON.stringify(SAMPLE_QUERY))).toEqual(SAMPLE_QUERY);
    expect(parseViewportQueryBody('{"hello":"world"}')).toBeNull();
    expect(parseViewportQueryBody('not-json')).toBeNull();
    expect(parseViewportQueryBody(null)).toBeNull();
  });
});

describe('createViewportPrescreener', () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it('deduplicates identical viewport queries and paginates boundedArticles with seed and lastInfo', async () => {
    const fetchFn = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(
        makePageResponse('100001', 'B1/3', {
          hasNextPage: true,
          seed: 'seed-abc',
          lastInfo: [0, 250, '100001'],
        }),
      )
      .mockResolvedValueOnce(
        makePageResponse('100002', '옥탑/4', {
          hasNextPage: false,
          seed: 'seed-abc',
          lastInfo: [1, 300, '100002'],
        }),
      );

    const received: InterceptedListingRecord[] = [];
    const prescreener = createViewportPrescreener({
      fetchFn,
      onBatch: (records) => received.push(...records),
      debounceMs: 10,
      maxPages: 3,
    });

    // Simulate boundedArticlesCount + articleClusters firing back-to-back for the same viewport
    prescreener.schedule(SAMPLE_QUERY);
    prescreener.schedule(SAMPLE_QUERY);

    await vi.waitFor(() => {
      expect(received).toHaveLength(2);
    });

    expect(fetchFn).toHaveBeenCalledTimes(2);
    const secondCallBody = JSON.parse(String(fetchFn.mock.calls[1]![1]!.body)) as {
      articlePagingRequest: { seed?: string; lastInfo: unknown[]; size: number };
    };
    expect(secondCallBody.articlePagingRequest.seed).toBe('seed-abc');
    expect(secondCallBody.articlePagingRequest.lastInfo).toEqual([0, 250, '100001']);
    expect(secondCallBody.articlePagingRequest.size).toBe(30);

    expect(received.map((r) => [r.articleId, r.floorKind])).toEqual([
      ['100001', 'basement'],
      ['100002', 'rooftop'],
    ]);

    // Scheduling the exact same viewport again after completion is a no-op
    prescreener.schedule(SAMPLE_QUERY);
    await new Promise((r) => setTimeout(r, 30));
    expect(fetchFn).toHaveBeenCalledTimes(2);

    prescreener.stop();
  });

  it('skips zoomed-out viewports below minPrecision and backs off on HTTP 429', async () => {
    const fetchFn = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(new Response('rate limited', { status: 429 }));

    const onBatch = vi.fn();
    const prescreener = createViewportPrescreener({
      fetchFn,
      onBatch,
      debounceMs: 5,
      minPrecision: 13,
    });

    // Zoomed-out precision (11 < 13) should be skipped
    prescreener.schedule({ ...SAMPLE_QUERY, precision: 11 });
    await new Promise((r) => setTimeout(r, 25));
    expect(fetchFn).not.toHaveBeenCalled();

    // Valid precision triggers fetch, gets 429, and enters cooldown
    prescreener.schedule(SAMPLE_QUERY);
    await vi.waitFor(() => {
      expect(fetchFn).toHaveBeenCalledTimes(1);
    });

    // Next distinct viewport during cooldown should be skipped
    prescreener.schedule({
      ...SAMPLE_QUERY,
      boundingBox: { left: 127.01, right: 127.05, top: 37.56, bottom: 37.52 },
    });
    await new Promise((r) => setTimeout(r, 25));
    expect(fetchFn).toHaveBeenCalledTimes(1);
    expect(onBatch).not.toHaveBeenCalled();

    prescreener.stop();
  });
});
