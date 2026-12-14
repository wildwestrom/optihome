import { describe, expect, it, vi } from 'vitest';
import { createEmptySearchCriteria } from '../../shared/domain/criteria';
import { ANTHROPIC_API_URL, ANTHROPIC_TOOL_NAME } from '../clients/anthropic';
import { GEMINI_API_BASE_URL, GEMINI_DEFAULT_MODEL } from '../clients/gemini';
import { requestChatTurnWithFallback } from './chatService';

describe('requestChatTurnWithFallback', () => {
  it('uses Gemini 4 Hydrogen first when GEMINI_API_KEY succeeds', async () => {
    const fetchFn = vi.fn<typeof fetch>().mockImplementation(async (input) => {
      const url = String(input);
      expect(url).toBe(`${GEMINI_API_BASE_URL}/${GEMINI_DEFAULT_MODEL}:generateContent`);
      return new Response(
        JSON.stringify({
          candidates: [
            {
              content: {
                parts: [{ text: JSON.stringify({ reply: 'Gemini OK', patch: {} }) }],
              },
            },
          ],
        }),
        { status: 200 },
      );
    });

    const result = await requestChatTurnWithFallback(
      { userMessage: 'hi', history: [], currentCriteria: createEmptySearchCriteria() },
      { GEMINI_API_KEY: 'gem-key', ANTHROPIC_API_KEY: 'ant-key' },
      fetchFn,
    );

    expect(result).toEqual({ reply: 'Gemini OK', patch: {} });
    expect(fetchFn).toHaveBeenCalledTimes(1);
  });

  it('falls back to Claude Haiku 5.5 when Gemini fails', async () => {
    const fetchFn = vi.fn<typeof fetch>().mockImplementation(async (input) => {
      const url = String(input);
      if (url.startsWith(GEMINI_API_BASE_URL)) {
        return new Response(JSON.stringify({ error: { message: 'Model unavailable' } }), {
          status: 503,
          statusText: 'Service Unavailable',
        });
      }
      expect(url).toBe(ANTHROPIC_API_URL);
      return new Response(
        JSON.stringify({
          content: [
            {
              type: 'tool_use',
              name: ANTHROPIC_TOOL_NAME,
              input: {
                reply: 'Claude fallback OK',
                patch: { hideTraps: true },
              },
            },
          ],
        }),
        { status: 200 },
      );
    });

    const result = await requestChatTurnWithFallback(
      { userMessage: '함정 매물 숨겨줘', history: [], currentCriteria: createEmptySearchCriteria() },
      { GEMINI_API_KEY: 'gem-key', ANTHROPIC_API_KEY: 'ant-key' },
      fetchFn,
    );

    expect(result).toEqual({ reply: 'Claude fallback OK', patch: { hideTraps: true } });
    expect(fetchFn).toHaveBeenCalledTimes(2);
  });

  it('reports both errors cleanly when Gemini and Claude fallback both fail', async () => {
    const fetchFn = vi.fn<typeof fetch>().mockImplementation(async (input) => {
      const url = String(input);
      if (url.startsWith(GEMINI_API_BASE_URL)) {
        return new Response(JSON.stringify({ error: { message: 'Quota exceeded' } }), {
          status: 429,
        });
      }
      return new Response(JSON.stringify({ error: { message: 'Overloaded' } }), {
        status: 529,
      });
    });

    await expect(
      requestChatTurnWithFallback(
        { userMessage: 'hi', history: [], currentCriteria: createEmptySearchCriteria() },
        { GEMINI_API_KEY: 'gem-key', ANTHROPIC_API_KEY: 'ant-key' },
        fetchFn,
      ),
    ).rejects.toThrow(/Gemini failed.*Quota exceeded.*Claude fallback also failed.*Overloaded/i);
  });
});
