import { describe, expect, it, vi } from 'vitest';
import { createInMemoryStorage } from '../shared/config/apiKeys';
import { createCommuteConstraint } from '../shared/domain/commute';
import { createEmptySearchCriteria } from '../shared/domain/criteria';
import { GEMINI_API_BASE_URL } from './clients/gemini';
import { NAVER_GEOCODE_URL } from './clients/naverGeocoder';
import { TRAVELTIME_TIME_MAP_URL } from './clients/travelTime';
import { createBackgroundRouter } from './router';

describe('background service worker router', () => {
  it('seeds dev API keys on initialize and reports configured key count on PING', async () => {
    const storage = createInMemoryStorage();
    const openOptionsPage = vi.fn().mockResolvedValue(undefined);
    const router = createBackgroundRouter({
      storage,
      devSeedKeys: {
        GEMINI_API_KEY: 'gem-dev',
        TRAVELTIME_APP_ID: 'tt-app',
      },
      openOptionsPage,
      now: () => 1700000000000,
    });

    await router.initialize();

    const response = await router.handleMessage({
      type: 'PING',
      bridgeStatus: { ok: true, naverMapsAvailable: true, href: 'https://fin.land.naver.com/map' },
    });

    expect(response).toEqual({
      ok: true,
      type: 'PONG',
      workerReady: true,
      configuredKeyCount: 2,
      totalKeyCount: 8,
      bridgeStatus: { ok: true, naverMapsAvailable: true, href: 'https://fin.land.naver.com/map' },
      timestamp: 1700000000000,
    });
  });

  it('opens the options page on OPEN_OPTIONS', async () => {
    const storage = createInMemoryStorage();
    const openOptionsPage = vi.fn().mockResolvedValue(undefined);
    const router = createBackgroundRouter({
      storage,
      devSeedKeys: {},
      openOptionsPage,
    });

    const response = await router.handleMessage({ type: 'OPEN_OPTIONS' });
    expect(openOptionsPage).toHaveBeenCalledTimes(1);
    expect(response).toEqual({ ok: true, type: 'OPTIONS_OPENED' });
  });

  it('returns an error response for unknown or malformed message payloads', async () => {
    const storage = createInMemoryStorage();
    const router = createBackgroundRouter({
      storage,
      devSeedKeys: {},
      openOptionsPage: vi.fn().mockResolvedValue(undefined),
    });

    expect((await router.handleMessage({ type: 'UNKNOWN' })).ok).toBe(false);
    expect((await router.handleMessage({ type: 'PING' })).ok).toBe(false);
    expect((await router.handleMessage({ type: 'PING', bridgeStatus: 'bad' })).ok).toBe(false);
  });

  it('handles COMPUTE_COMMUTE_OVERLAY using stored API keys and returns CommuteOverlayState', async () => {
    const storage = createInMemoryStorage();
    const fetchMock = vi.fn<typeof fetch>().mockImplementation(async (input) => {
      const url = String(input);
      if (url.startsWith(NAVER_GEOCODE_URL)) {
        return new Response(
          JSON.stringify({
            status: 'OK',
            addresses: [{ x: '127.0276', y: '37.4979', roadAddress: '서울 강남구' }],
          }),
          { status: 200 },
        );
      }
      if (url === TRAVELTIME_TIME_MAP_URL) {
        return new Response(
          JSON.stringify({
            type: 'FeatureCollection',
            features: [
              {
                type: 'Feature',
                properties: {},
                geometry: {
                  type: 'Polygon',
                  coordinates: [
                    [
                      [127.0, 37.48],
                      [127.06, 37.48],
                      [127.06, 37.52],
                      [127.0, 37.52],
                      [127.0, 37.48],
                    ],
                  ],
                },
              },
            ],
          }),
          { status: 200 },
        );
      }
      throw new Error(`Unexpected URL: ${url}`);
    });

    const router = createBackgroundRouter({
      storage,
      devSeedKeys: {
        'X-NCP-APIGW-API-KEY-ID': 'ncp-id',
        'X-NCP-APIGW-API-KEY': 'ncp-secret',
        TRAVELTIME_APP_ID: 'tt-app',
        TRAVELTIME_API_KEY: 'tt-key',
      },
      openOptionsPage: vi.fn().mockResolvedValue(undefined),
      fetchFn: fetchMock,
      now: () => Date.parse('2026-12-14T12:00:00Z'),
    });

    const response = await router.handleMessage({
      type: 'COMPUTE_COMMUTE_OVERLAY',
      constraints: [
        createCommuteConstraint({
          label: '강남역',
          maxTravelMinutes: 30,
          priority: 'required',
        }),
      ],
    });

    expect(response.ok).toBe(true);
    if (response.ok && response.type === 'COMMUTE_OVERLAY_RESULT') {
      expect(response.overlay.requiredIntersectionEmpty).toBe(false);
      expect(response.overlay.requiredZone?.type).toBe('Polygon');
      expect(response.overlay.fitBounds).toEqual({
        south: 37.48,
        west: 127.0,
        north: 37.52,
        east: 127.06,
      });
    }
  });

  it('handles CHAT_TURN using stored GEMINI_API_KEY and returns structured reply and patch', async () => {
    const storage = createInMemoryStorage();
    const fetchMock = vi.fn<typeof fetch>().mockImplementation(async (input) => {
      const url = String(input);
      expect(url.startsWith(GEMINI_API_BASE_URL)).toBe(true);
      return new Response(
        JSON.stringify({
          candidates: [
            {
              content: {
                parts: [
                  {
                    text: JSON.stringify({
                      reply: '오피스텔 월세 80만원 이하로 설정했습니다.',
                      patch: {
                        housingTypes: { kind: 'set', value: ['officetel'] },
                        deals: { kind: 'set', value: ['wolse'] },
                        budget: { maxMonthlyRent: { kind: 'set', value: 80 } },
                      },
                    }),
                  },
                ],
              },
            },
          ],
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      );
    });

    const router = createBackgroundRouter({
      storage,
      devSeedKeys: { GEMINI_API_KEY: 'gem-key' },
      openOptionsPage: vi.fn().mockResolvedValue(undefined),
      fetchFn: fetchMock,
    });

    const response = await router.handleMessage({
      type: 'CHAT_TURN',
      userMessage: '오피스텔 월세 80만원 이하',
      history: [],
      currentCriteria: createEmptySearchCriteria(),
    });

    expect(response).toEqual({
      ok: true,
      type: 'CHAT_TURN_RESULT',
      reply: '오피스텔 월세 80만원 이하로 설정했습니다.',
      patch: {
        housingTypes: { kind: 'set', value: ['officetel'] },
        deals: { kind: 'set', value: ['wolse'] },
        budget: { maxMonthlyRent: { kind: 'set', value: 80 } },
      },
    });
  });

  it('returns an actionable error on CHAT_TURN when GEMINI_API_KEY is missing', async () => {
    const storage = createInMemoryStorage();
    const router = createBackgroundRouter({
      storage,
      devSeedKeys: {},
      openOptionsPage: vi.fn().mockResolvedValue(undefined),
    });

    const response = await router.handleMessage({
      type: 'CHAT_TURN',
      userMessage: '강남역 30분 이내',
      history: [],
      currentCriteria: createEmptySearchCriteria(),
    });

    expect(response.ok).toBe(false);
    if (!response.ok) {
      expect(response.error).toMatch(/GEMINI_API_KEY.*Settings/i);
    }
  });

  it('handles CLASSIFY_LISTING_TRAPS via Liquid primary and returns classified outcomes', async () => {
    const storage = createInMemoryStorage();
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(
        JSON.stringify({
          model: 'd1.3-ultra',
          answers: {
            floor_kind: { type: 'choice', choice: 'standard', confidence: 0.99, probabilities: {} },
          },
        }),
        { status: 200 },
      ),
    );
    const router = createBackgroundRouter({
      storage,
      devSeedKeys: { LIQUID_API_KEY: 'liq-dev' },
      openOptionsPage: vi.fn().mockResolvedValue(undefined),
      fetchFn: fetchMock,
    });

    const response = await router.handleMessage({
      type: 'CLASSIFY_LISTING_TRAPS',
      items: [
        {
          articleId: '9001',
          housingType: 'officetel',
          deal: 'wolse',
          floorInfo: '저/15',
          title: '역삼 오피스텔',
          rawDescription: '지하철 2호선 역삼역 도보 3분',
          needs: { floorKind: true, shortTerm: false, partialUnit: false },
        },
      ],
    });

    expect(response).toEqual({
      ok: true,
      type: 'CLASSIFY_LISTING_TRAPS_RESULT',
      outcomes: [{ articleId: '9001', floorKind: 'standard' }],
    });
  });
});
