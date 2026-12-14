import { describe, expect, it, vi } from 'vitest';
import { buildAnthropicRequest } from '../../background/clients/anthropic';
import { buildGeminiRequest } from '../../background/clients/gemini';
import { buildNaverGeocodeRequest } from '../../background/clients/naverGeocoder';
import { buildTravelTimeRequest } from '../../background/clients/travelTime';
import { createBackgroundRouter } from '../../background/router';
import { requestChatTurnWithFallback } from '../../background/services/chatService';
import { computeCommuteOverlay } from '../../background/services/commuteIsochroneService';
import { createEmptySearchCriteria } from '../domain/criteria';
import { API_KEY_NAMES, createInMemoryStorage } from './apiKeys';
import { OPTIHOME_CLIENT_HEADER, OPTIHOME_CLIENT_VALUE } from './proxy';

const PROXY_URL = 'https://optihome.example.workers.dev/';

const EMPTY_PATCH_PAYLOAD = {
  reply: '조건을 반영했습니다.',
  patch: {
    housingTypes: { kind: 'keep', value: null },
    deals: { kind: 'keep', value: null },
    budget: {
      maxSale: { kind: 'keep', value: null },
      maxDeposit: { kind: 'keep', value: null },
      maxMonthlyRent: { kind: 'keep', value: null },
    },
    minFloorSpace: { kind: 'keep', value: null },
    maxFloorSpace: { kind: 'keep', value: null },
    commutes: { clearAll: false, removeLabels: [], upserts: [] },
    hideTraps: null,
  },
};

describe('proxy fallback routing', () => {
  it('routes Gemini through proxy when API key is missing, and direct when key is set', () => {
    const params = {
      userMessage: '강남역 30분 이내',
      history: [],
      currentCriteria: createEmptySearchCriteria(),
    };

    const proxied = buildGeminiRequest(params, '', PROXY_URL);
    expect(proxied.url).toBe(
      'https://optihome.example.workers.dev/api/gemini/gemini-4-hydrogen',
    );
    expect(proxied.headers[OPTIHOME_CLIENT_HEADER]).toBe(OPTIHOME_CLIENT_VALUE);
    expect(proxied.headers['x-goog-api-key']).toBeUndefined();

    const direct = buildGeminiRequest(params, 'user-key', PROXY_URL);
    expect(direct.url).toContain('generativelanguage.googleapis.com');
    expect(direct.headers['x-goog-api-key']).toBe('user-key');
  });

  it('routes Anthropic through proxy when API key is missing', () => {
    const params = {
      userMessage: '월세 100 이하',
      history: [],
      currentCriteria: createEmptySearchCriteria(),
    };

    const proxied = buildAnthropicRequest(params, '', PROXY_URL);
    expect(proxied.url).toBe('https://optihome.example.workers.dev/api/anthropic');
    expect(proxied.headers[OPTIHOME_CLIENT_HEADER]).toBe(OPTIHOME_CLIENT_VALUE);
    expect(proxied.headers['x-api-key']).toBeUndefined();
  });

  it('routes TravelTime through proxy when credentials are missing', () => {
    const proxied = buildTravelTimeRequest(
      { center: { lat: 37.5, lng: 127.0 }, maxTravelMinutes: 30 },
      { appId: '', apiKey: '' },
      new Date('2026-12-15T00:00:00Z'),
      PROXY_URL,
    );
    expect(proxied.url).toBe('https://optihome.example.workers.dev/api/traveltime');
    expect(proxied.headers[OPTIHOME_CLIENT_HEADER]).toBe(OPTIHOME_CLIENT_VALUE);
    expect(proxied.headers['X-Api-Key']).toBeUndefined();
  });

  it('routes Naver Geocode through proxy when credentials are missing', () => {
    const proxied = buildNaverGeocodeRequest(
      '강남역',
      { clientId: '', clientSecret: '' },
      PROXY_URL,
    );
    expect(proxied.url).toBe(
      'https://optihome.example.workers.dev/api/naver-geocode?query=%EA%B0%95%EB%82%A8%EC%97%AD',
    );
    expect(proxied.headers[OPTIHOME_CLIENT_HEADER]).toBe(OPTIHOME_CLIENT_VALUE);
    expect(proxied.headers['X-NCP-APIGW-API-KEY']).toBeUndefined();
  });

  it('falls back from proxied Gemini to proxied Anthropic when API keys are empty', async () => {
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ error: { message: 'rate limited' } }), { status: 429 }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            content: [
              {
                type: 'tool_use',
                name: 'update_search_criteria',
                input: EMPTY_PATCH_PAYLOAD,
              },
            ],
          }),
          { status: 200 },
        ),
      );

    const result = await requestChatTurnWithFallback(
      {
        userMessage: '강남역 30분',
        history: [],
        currentCriteria: createEmptySearchCriteria(),
      },
      {},
      fetchMock,
      PROXY_URL,
    );

    expect(result.reply).toBe('조건을 반영했습니다.');
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      'https://optihome.example.workers.dev/api/gemini/gemini-4-hydrogen',
    );
    expect(fetchMock.mock.calls[1]?.[0]).toBe(
      'https://optihome.example.workers.dev/api/anthropic',
    );
  });

  it('computes commute overlay via proxy with zero stored API keys', async () => {
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            status: 'OK',
            addresses: [{ x: '127.0276', y: '37.4979', roadAddress: '서울 강남구 강남대로' }],
          }),
          { status: 200 },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            type: 'FeatureCollection',
            features: [
              {
                type: 'Feature',
                geometry: {
                  type: 'Polygon',
                  coordinates: [
                    [
                      [127.0, 37.48],
                      [127.05, 37.48],
                      [127.05, 37.52],
                      [127.0, 37.52],
                      [127.0, 37.48],
                    ],
                  ],
                },
              },
            ],
          }),
          { status: 200 },
        ),
      );

    const overlay = await computeCommuteOverlay(
      [
        {
          label: '강남역',
          maxTravelMinutes: 30,
          priority: 'required',
          transportMode: 'publicTransit',
        },
      ],
      {},
      { fetchFn: fetchMock, proxyBaseUrl: PROXY_URL },
    );

    expect(overlay.requiredZone).not.toBeNull();
    expect(overlay.requiredIntersectionEmpty).toBe(false);
    expect(fetchMock.mock.calls[0]?.[0]).toContain(
      'https://optihome.example.workers.dev/api/naver-geocode',
    );
    expect(fetchMock.mock.calls[1]?.[0]).toBe(
      'https://optihome.example.workers.dev/api/traveltime',
    );
  });

  it('reports all keys configured in PING when proxyBaseUrl is active', async () => {
    const router = createBackgroundRouter({
      storage: createInMemoryStorage(),
      devSeedKeys: {},
      proxyBaseUrl: PROXY_URL,
      openOptionsPage: async () => {},
    });

    const res = await router.handleMessage({
      type: 'PING',
      bridgeStatus: { ok: true, naverMapsAvailable: true, href: 'https://fin.land.naver.com/map' },
    });
    expect(res).toMatchObject({
      ok: true,
      type: 'PONG',
      configuredKeyCount: API_KEY_NAMES.length,
      totalKeyCount: API_KEY_NAMES.length,
    });
  });
});
