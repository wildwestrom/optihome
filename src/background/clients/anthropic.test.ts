import { describe, expect, it, vi } from 'vitest';
import { createEmptySearchCriteria } from '../../shared/domain/criteria';
import {
  ANTHROPIC_API_URL,
  ANTHROPIC_DEFAULT_MODEL,
  ANTHROPIC_TOOL_NAME,
  AnthropicError,
  buildAnthropicRequest,
  parseAnthropicChatResponse,
  requestAnthropicChatTurn,
} from './anthropic';

describe('Anthropic fallback client', () => {
  it('builds a forced tool_use Messages API request without deprecated temperature', () => {
    const req = buildAnthropicRequest(
      {
        userMessage: '세종대학교 30분 이내 출근',
        history: [{ role: 'user', content: '안녕하세요' }],
        currentCriteria: createEmptySearchCriteria(),
      },
      'ant-secret-key',
    );

    expect(req.url).toBe(ANTHROPIC_API_URL);
    expect(req.headers['x-api-key']).toBe('ant-secret-key');
    expect(req.headers['anthropic-dangerous-direct-browser-access']).toBe('true');
    expect(req.body.model).toBe(ANTHROPIC_DEFAULT_MODEL);
    expect('temperature' in req.body).toBe(false);
    expect(req.body.tool_choice).toEqual({ type: 'tool', name: ANTHROPIC_TOOL_NAME });
    expect(req.body.messages).toEqual([
      { role: 'user', content: '안녕하세요' },
      { role: 'user', content: '세종대학교 30분 이내 출근' },
    ]);
  });

  it('parses a valid update_search_criteria tool_use response', () => {
    const parsed = parseAnthropicChatResponse({
      content: [
        {
          type: 'tool_use',
          name: ANTHROPIC_TOOL_NAME,
          input: {
            reply: '세종대학교 30분 이내 대중교통 통근 조건을 추가했습니다.',
            patch: {
              commutes: {
                upserts: [
                  {
                    label: '세종대학교',
                    maxTravelMinutes: 30,
                    priority: 'required',
                    transportMode: 'publicTransit',
                  },
                ],
              },
            },
          },
        },
      ],
    });

    expect(parsed.reply).toContain('세종대학교');
    expect(parsed.patch.commutes?.upserts).toHaveLength(1);
    expect(parsed.patch.commutes?.upserts?.[0]?.label).toBe('세종대학교');
  });

  it('throws AnthropicError when response omits the tool_use block or returns HTTP error', async () => {
    expect(() => parseAnthropicChatResponse({ content: [{ type: 'text', text: 'hi' }] })).toThrow(
      AnthropicError,
    );

    const fetchFn = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(JSON.stringify({ error: { message: 'invalid x-api-key' } }), {
        status: 401,
        statusText: 'Unauthorized',
      }),
    );

    await expect(
      requestAnthropicChatTurn(
        {
          userMessage: 'hello',
          history: [],
          currentCriteria: createEmptySearchCriteria(),
        },
        'bad-key',
        fetchFn,
      ),
    ).rejects.toThrow(/Anthropic API HTTP 401.*invalid x-api-key/i);
  });
});
