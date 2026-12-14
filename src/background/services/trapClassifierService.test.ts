import { describe, expect, it, vi } from 'vitest';
import {
  DEFAULT_JEV_ENDPOINT,
  DEFAULT_LIQUID_ENDPOINT,
} from '../clients/systemOne';
import { classifyListingTrapsWithFallback } from './trapClassifierService';

describe('classifyListingTrapsWithFallback', () => {
  it('uses Liquid d1.3-ultra primary and asks only the requested trap questions', async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(
        JSON.stringify({
          model: 'd1.3-ultra',
          answers: {
            floor_kind: { type: 'choice', choice: 'standard', confidence: 0.99, probabilities: {} },
            short_term: { type: 'choice', choice: 'no', confidence: 0.97, probabilities: {} },
          },
        }),
        { status: 200 },
      ),
    );

    const results = await classifyListingTrapsWithFallback(
      [
        {
          articleId: '1001',
          housingType: 'officetel',
          deal: 'wolse',
          floorInfo: '저/15',
          title: '역삼역 오피스텔',
          rawDescription: '지하철 2호선 역삼역 도보 3분, 지하주차장, 단기 불가',
          needs: { floorKind: true, shortTerm: true, partialUnit: false },
        },
      ],
      { LIQUID_API_KEY: 'liq-key', TYPESAFE_API_KEY: 'jev-key' },
      fetchMock,
    );

    expect(results).toEqual([
      {
        articleId: '1001',
        floorKind: 'standard',
        isShortTerm: false,
      },
    ]);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe(DEFAULT_LIQUID_ENDPOINT);
    const body = JSON.parse(String(init?.body)) as { questions: Record<string, unknown> };
    expect(Object.keys(body.questions).sort()).toEqual(['floor_kind', 'short_term']);
  });

  it('automatically falls back to Jev when Liquid fails', async () => {
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(new Response('Liquid unavailable', { status: 503 }))
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            model: 'jev-latest',
            answers: {
              floor_kind: { type: 'choice', choice: 'basement', confidence: 0.94, probabilities: {} },
              partial_unit: { type: 'choice', choice: 'yes', confidence: 0.92, probabilities: {} },
            },
          }),
          { status: 200 },
        ),
      );

    const results = await classifyListingTrapsWithFallback(
      [
        {
          articleId: '2002',
          housingType: 'villa',
          deal: 'wolse',
          floorInfo: null,
          title: '자양동 다세대',
          rawDescription: '반지하 원룸 세대분리 부분임대',
          needs: { floorKind: true, shortTerm: false, partialUnit: true },
        },
      ],
      { LIQUID_API_KEY: 'liq-key', TYPESAFE_API_KEY: 'jev-key' },
      fetchMock,
    );

    expect(results).toEqual([
      {
        articleId: '2002',
        floorKind: 'basement',
        isPartialUnit: true,
      },
    ]);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[0]![0]).toBe(DEFAULT_LIQUID_ENDPOINT);
    expect(fetchMock.mock.calls[1]![0]).toBe(DEFAULT_JEV_ENDPOINT);
  });

  it('routes through Cloudflare Worker proxy when no direct API keys are set', async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(
        JSON.stringify({
          model: 'd1.3-ultra',
          answers: {
            partial_unit: { type: 'choice', choice: 'no', confidence: 0.96, probabilities: {} },
          },
        }),
        { status: 200 },
      ),
    );

    const results = await classifyListingTrapsWithFallback(
      [
        {
          articleId: '3003',
          housingType: 'officetel',
          deal: 'wolse',
          floorInfo: '9/15',
          title: '강남 오피스텔',
          rawDescription: '주방 분리형 원룸',
          needs: { floorKind: false, shortTerm: false, partialUnit: true },
        },
      ],
      {},
      fetchMock,
      'https://proxy.optihome.example',
    );

    expect(results).toEqual([{ articleId: '3003', isPartialUnit: false }]);
    expect(fetchMock.mock.calls[0]![0]).toBe('https://proxy.optihome.example/api/liquid');
  });

  it('throws when neither direct keys nor proxy are configured', async () => {
    await expect(
      classifyListingTrapsWithFallback(
        [
          {
            articleId: '4004',
            housingType: 'officetel',
            deal: 'wolse',
            floorInfo: null,
            title: '테스트',
            rawDescription: '지하철 3분',
            needs: { floorKind: true, shortTerm: false, partialUnit: false },
          },
        ],
        {},
      ),
    ).rejects.toThrow(/LIQUID_API_KEY|TYPESAFE_API_KEY/);
  });
});
