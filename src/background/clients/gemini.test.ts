import { describe, expect, it, vi } from 'vitest';
import { createEmptySearchCriteria } from '../../shared/domain/criteria';
import {
  GEMINI_DEFAULT_MODEL,
  GEMINI_RESPONSE_SCHEMA,
  GeminiError,
  buildGeminiRequest,
  parseGeminiChatResponse,
  requestGeminiChatTurn,
} from './gemini';

describe('Gemini client request building', () => {
  it('throws an actionable error mentioning Settings when GEMINI_API_KEY is missing', () => {
    expect(() =>
      buildGeminiRequest(
        {
          userMessage: '강남역 30분 이내 전세 3억 이하',
          history: [],
          currentCriteria: createEmptySearchCriteria(),
        },
        '   ',
      ),
    ).toThrow(/GEMINI_API_KEY.*Settings/i);
  });

  it('builds a structured-output generateContent request with history and current criteria', () => {
    const req = buildGeminiRequest(
      {
        userMessage: '월세는 100만원 이하로 해줘',
        history: [
          { role: 'user', content: '오피스텔 찾아요' },
          { role: 'assistant', content: '오피스텔로 설정했습니다.' },
        ],
        currentCriteria: {
          ...createEmptySearchCriteria(),
          housingTypes: ['officetel'],
        },
      },
      'gem-secret-key',
    );

    expect(req.url).toContain(`/models/${GEMINI_DEFAULT_MODEL}:generateContent`);
    expect(req.headers['x-goog-api-key']).toBe('gem-secret-key');
    expect(req.body.generationConfig.responseMimeType).toBe('application/json');
    expect(req.body.generationConfig.responseSchema).toBe(GEMINI_RESPONSE_SCHEMA);
    expect(req.body.systemInstruction.parts[0]?.text).toContain('"officetel"');
    expect(req.body.contents).toEqual([
      { role: 'user', parts: [{ text: '오피스텔 찾아요' }] },
      { role: 'model', parts: [{ text: '오피스텔로 설정했습니다.' }] },
      { role: 'user', parts: [{ text: '월세는 100만원 이하로 해줘' }] },
    ]);
  });
});

describe('Gemini structured-output parsing & validation', () => {
  it('parses a valid CriteriaPatch with housingTypes, deals, budget, floorSpace, commutes, and hideTraps', () => {
    const geminiPayload = {
      candidates: [
        {
          content: {
            parts: [
              {
                text: JSON.stringify({
                  reply: '강남역 30분 이내 아파트 전세(보증금 5억 이하, 전용 59㎡ 이상)로 설정했습니다.',
                  patch: {
                    housingTypes: { kind: 'set', value: ['apartment'] },
                    deals: { kind: 'set', value: ['jeonse'] },
                    budget: {
                      maxSale: { kind: 'keep' },
                      maxDeposit: { kind: 'set', value: 50000 },
                      maxMonthlyRent: { kind: 'clear' },
                    },
                    minFloorSpace: { kind: 'set', value: 59 },
                    maxFloorSpace: { kind: 'keep' },
                    commutes: {
                      clearAll: false,
                      removeLabels: ['서울역'],
                      upserts: [
                        {
                          label: '강남역',
                          maxTravelMinutes: 30,
                          priority: 'required',
                          transportMode: 'publicTransit',
                        },
                      ],
                    },
                    hideTraps: true,
                  },
                }),
              },
            ],
          },
        },
      ],
    };

    const parsed = parseGeminiChatResponse(geminiPayload);

    expect(parsed.reply).toContain('강남역 30분 이내');
    expect(parsed.patch).toEqual({
      housingTypes: { kind: 'set', value: ['apartment'] },
      deals: { kind: 'set', value: ['jeonse'] },
      budget: {
        maxSale: { kind: 'keep' },
        maxDeposit: { kind: 'set', value: 50000 },
        maxMonthlyRent: { kind: 'clear' },
      },
      minFloorSpace: { kind: 'set', value: 59 },
      maxFloorSpace: { kind: 'keep' },
      commutes: {
        clearAll: false,
        removeLabels: ['서울역'],
        upserts: [
          {
            label: '강남역',
            maxTravelMinutes: 30,
            priority: 'required',
            transportMode: 'publicTransit',
          },
        ],
      },
      hideTraps: true,
    });
  });

  it('accepts minimal patches with omitted optional fields and strips markdown code fences', () => {
    const geminiPayload = {
      candidates: [
        {
          content: {
            parts: [
              {
                text: '```json\n{"reply":"예산 범위를 알려주세요.","patch":{}}\n```',
              },
            ],
          },
        },
      ],
    };

    const parsed = parseGeminiChatResponse(geminiPayload);
    expect(parsed.reply).toBe('예산 범위를 알려주세요.');
    expect(parsed.patch).toEqual({});
  });

  it('rejects invalid housingType or deal enum values', () => {
    const badPayload = {
      candidates: [
        {
          content: {
            parts: [
              {
                text: JSON.stringify({
                  reply: 'Updated',
                  patch: {
                    housingTypes: { kind: 'set', value: ['castle'] },
                  },
                }),
              },
            ],
          },
        },
      ],
    };

    expect(() => parseGeminiChatResponse(badPayload)).toThrow(GeminiError);
  });

  it('rejects invalid commute constraints (non-positive minutes or unknown priority)', () => {
    const badPayload = {
      candidates: [
        {
          content: {
            parts: [
              {
                text: JSON.stringify({
                  reply: 'Updated',
                  patch: {
                    commutes: {
                      upserts: [
                        {
                          label: '강남역',
                          maxTravelMinutes: 0,
                          priority: 'required',
                          transportMode: 'publicTransit',
                        },
                      ],
                    },
                  },
                }),
              },
            ],
          },
        },
      ],
    };

    expect(() => parseGeminiChatResponse(badPayload)).toThrow(GeminiError);
  });

  it('rejects empty or non-JSON model responses', () => {
    expect(() => parseGeminiChatResponse({ candidates: [] })).toThrow(GeminiError);
    expect(() =>
      parseGeminiChatResponse({
        candidates: [{ content: { parts: [{ text: 'not json' }] } }],
      }),
    ).toThrow(GeminiError);
  });
});

describe('requestGeminiChatTurn HTTP handling', () => {
  it('surfaces Gemini API HTTP error messages cleanly', async () => {
    const fetchFn = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(JSON.stringify({ error: { message: 'API key not valid.' } }), {
        status: 400,
        statusText: 'Bad Request',
        headers: { 'Content-Type': 'application/json' },
      }),
    );

    await expect(
      requestGeminiChatTurn(
        {
          userMessage: 'hello',
          history: [],
          currentCriteria: createEmptySearchCriteria(),
        },
        'bad-key',
        fetchFn,
      ),
    ).rejects.toThrow(/Gemini API HTTP 400.*API key not valid/i);
  });
});
