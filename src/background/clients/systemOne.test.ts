import { describe, expect, it, vi } from 'vitest';
import {
  DEFAULT_JEV_ENDPOINT,
  DEFAULT_JEV_MODEL,
  DEFAULT_LIQUID_ENDPOINT,
  DEFAULT_LIQUID_MODEL,
  requestSystemOneChoices,
} from './systemOne';

describe('requestSystemOneChoices', () => {
  it('calls Liquid d1.3-ultra directly with Bearer auth and parses choice answers', async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(
        JSON.stringify({
          model: 'd1.3-ultra',
          answers: {
            floor_kind: {
              type: 'choice',
              choice: 'standard',
              confidence: 0.98,
              probabilities: { standard: 0.98, basement: 0.01, rooftop: 0.01 },
            },
          },
          usage: { input_tokens: 80, output_tokens: 4 },
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    );

    const result = await requestSystemOneChoices(
      {
        provider: 'liquid',
        apiKey: 'liq-test-key',
        state: { floorInfo: '저/15', description: '지하철 2호선 역삼역 도보 3분' },
        questions: {
          floor_kind: {
            instructions: '실제 거주 층 유형을 판별하세요.',
            criteria: {
              standard: '일반 지상층',
              basement: '반지하 또는 지하층',
              rooftop: '옥탑방',
            },
          },
        },
      },
      fetchMock,
    );

    expect(result).toEqual({ floor_kind: 'standard' });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe(DEFAULT_LIQUID_ENDPOINT);
    expect(init?.method).toBe('POST');
    expect((init?.headers as Record<string, string>).Authorization).toBe('Bearer liq-test-key');
    const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
    expect(body.model).toBe(DEFAULT_LIQUID_MODEL);
    expect((body.questions as Record<string, Record<string, unknown>>).floor_kind?.type).toBe(
      'choice',
    );
  });

  it('routes through proxy when apiKey is empty and proxyBaseUrl is configured', async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(
        JSON.stringify({
          model: 'jev-latest',
          answers: {
            short_term: {
              type: 'choice',
              choice: 'no',
              confidence: 0.95,
              probabilities: { yes: 0.05, no: 0.95 },
            },
          },
          usage: { input_tokens: 60, output_tokens: 4 },
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    );

    const result = await requestSystemOneChoices(
      {
        provider: 'jev',
        apiKey: '',
        proxyBaseUrl: 'https://optihome.example.com/',
        state: { description: '단기 불가, 1년 이상 계약' },
        questions: {
          short_term: {
            instructions: '단기임대 매물인지 판별하세요.',
            criteria: { yes: '단기임대', no: '일반 장기임대' },
          },
        },
      },
      fetchMock,
    );

    expect(result).toEqual({ short_term: 'no' });
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe('https://optihome.example.com/api/jev');
    const headers = init?.headers as Record<string, string>;
    expect(headers['X-OptiHome-Client']).toBe('optihome-mv3');
    expect(headers.Authorization).toBeUndefined();
    const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
    expect(body.model).toBe(DEFAULT_JEV_MODEL);
  });

  it('calls Jev directly when apiKey is set', async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(
        JSON.stringify({
          model: 'jev-latest',
          answers: {
            partial_unit: { type: 'choice', choice: 'yes', confidence: 0.9, probabilities: {} },
          },
        }),
        { status: 200 },
      ),
    );

    const result = await requestSystemOneChoices(
      {
        provider: 'jev',
        apiKey: 'ts-key',
        state: { description: '세대분리 부분임대' },
        questions: {
          partial_unit: {
            instructions: '부분임대인지 판별하세요.',
            criteria: { yes: '부분임대', no: '독립 세대' },
          },
        },
      },
      fetchMock,
    );

    expect(result).toEqual({ partial_unit: 'yes' });
    expect(fetchMock.mock.calls[0]![0]).toBe(DEFAULT_JEV_ENDPOINT);
  });

  it('throws on HTTP error or choice outside allowed criteria', async () => {
    const errorFetch = vi
      .fn<typeof fetch>()
      .mockResolvedValue(new Response('rate limited', { status: 429 }));

    await expect(
      requestSystemOneChoices(
        {
          provider: 'liquid',
          apiKey: 'k',
          state: {},
          questions: { q: { instructions: 'i', criteria: { a: 'a', b: 'b' } } },
        },
        errorFetch,
      ),
    ).rejects.toThrow(/429/);

    const invalidChoiceFetch = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(
        JSON.stringify({
          answers: { q: { type: 'choice', choice: 'unexpected' } },
        }),
        { status: 200 },
      ),
    );

    await expect(
      requestSystemOneChoices(
        {
          provider: 'liquid',
          apiKey: 'k',
          state: {},
          questions: { q: { instructions: 'i', criteria: { a: 'a', b: 'b' } } },
        },
        invalidChoiceFetch,
      ),
    ).rejects.toThrow(/unexpected/);
  });
});
