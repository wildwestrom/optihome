import { describe, expect, it, vi } from 'vitest';
import { createEmptySearchCriteria } from '../../shared/domain/criteria';
import { ANTHROPIC_API_URL, ANTHROPIC_TOOL_NAME } from '../clients/anthropic';
import { GEMINI_API_BASE_URL, GEMINI_DEFAULT_MODEL } from '../clients/gemini';
import { requestChatTurnWithFallback } from './chatService';

const PROXY_URL = 'https://optihome.example.workers.dev';

function makeClaudeResponse(reply: string, patch: Record<string, unknown> = {}): Response {
  return new Response(
    JSON.stringify({
      content: [
        {
          type: 'tool_use',
          name: ANTHROPIC_TOOL_NAME,
          input: { reply, patch },
        },
      ],
    }),
    { status: 200 },
  );
}

function makeGeminiResponse(reply: string, patch: Record<string, unknown> = {}): Response {
  return new Response(
    JSON.stringify({
      candidates: [
        {
          content: {
            parts: [{ text: JSON.stringify({ reply, patch }) }],
          },
        },
      ],
    }),
    { status: 200 },
  );
}

function defaultParams(userMessage = 'hi') {
  return { userMessage, history: [], currentCriteria: createEmptySearchCriteria() };
}

describe('requestChatTurnWithFallback', () => {
  it('uses Claude Haiku 5.5 first when ANTHROPIC_API_KEY succeeds', async () => {
    const fetchFn = vi.fn<typeof fetch>().mockImplementation(async (input) => {
      expect(String(input)).toBe(ANTHROPIC_API_URL);
      return makeClaudeResponse('Claude OK');
    });

    const result = await requestChatTurnWithFallback(
      defaultParams(),
      { GEMINI_API_KEY: 'gem-key', ANTHROPIC_API_KEY: 'ant-key' },
      fetchFn,
    );

    expect(result).toEqual({ reply: 'Claude OK', patch: {} });
    expect(fetchFn).toHaveBeenCalledTimes(1);
  });

  it('falls back to Gemini 4 Hydrogen when Claude fails', async () => {
    const fetchFn = vi.fn<typeof fetch>().mockImplementation(async (input) => {
      const url = String(input);
      if (url === ANTHROPIC_API_URL) {
        return new Response(JSON.stringify({ error: { message: 'Overloaded' } }), {
          status: 529,
          statusText: 'Overloaded',
        });
      }
      expect(url).toBe(`${GEMINI_API_BASE_URL}/${GEMINI_DEFAULT_MODEL}:generateContent`);
      return makeGeminiResponse('Gemini fallback OK', { hideTraps: true });
    });

    const result = await requestChatTurnWithFallback(
      defaultParams('함정 매물 숨겨줘'),
      { GEMINI_API_KEY: 'gem-key', ANTHROPIC_API_KEY: 'ant-key' },
      fetchFn,
    );

    expect(result).toEqual({ reply: 'Gemini fallback OK', patch: { hideTraps: true } });
    expect(fetchFn).toHaveBeenCalledTimes(2);
  });

  it('reports both errors cleanly when Claude and Gemini fallback both fail', async () => {
    const fetchFn = vi.fn<typeof fetch>().mockImplementation(async (input) => {
      if (String(input) === ANTHROPIC_API_URL) {
        return new Response(JSON.stringify({ error: { message: 'Overloaded' } }), {
          status: 529,
        });
      }
      return new Response(JSON.stringify({ error: { message: 'Quota exceeded' } }), {
        status: 429,
      });
    });

    await expect(
      requestChatTurnWithFallback(
        defaultParams(),
        { GEMINI_API_KEY: 'gem-key', ANTHROPIC_API_KEY: 'ant-key' },
        fetchFn,
      ),
    ).rejects.toThrow(/Claude failed.*Overloaded.*Gemini fallback also failed.*Quota exceeded/i);
  });

  it('prefers direct GEMINI_API_KEY over proxied Claude when only GEMINI_API_KEY is set', async () => {
    const fetchFn = vi.fn<typeof fetch>().mockImplementation(async (input) => {
      expect(String(input)).toBe(`${GEMINI_API_BASE_URL}/${GEMINI_DEFAULT_MODEL}:generateContent`);
      return makeGeminiResponse('Direct Gemini OK');
    });

    const result = await requestChatTurnWithFallback(
      defaultParams(),
      { GEMINI_API_KEY: 'gem-key' },
      fetchFn,
      PROXY_URL,
    );

    expect(result).toEqual({ reply: 'Direct Gemini OK', patch: {} });
    expect(fetchFn).toHaveBeenCalledTimes(1);
  });

  it('falls back to proxied Claude when direct GEMINI_API_KEY fails and proxy is active', async () => {
    const calledUrls: string[] = [];
    const fetchFn = vi.fn<typeof fetch>().mockImplementation(async (input) => {
      const url = String(input);
      calledUrls.push(url);
      if (url.startsWith(GEMINI_API_BASE_URL)) {
        return new Response(JSON.stringify({ error: { message: 'Quota exceeded' } }), {
          status: 429,
        });
      }
      expect(url).toBe(`${PROXY_URL}/api/anthropic`);
      return makeClaudeResponse('Proxied Claude fallback OK');
    });

    const result = await requestChatTurnWithFallback(
      defaultParams(),
      { GEMINI_API_KEY: 'gem-key' },
      fetchFn,
      PROXY_URL,
    );

    expect(result).toEqual({ reply: 'Proxied Claude fallback OK', patch: {} });
    expect(calledUrls).toEqual([
      `${GEMINI_API_BASE_URL}/${GEMINI_DEFAULT_MODEL}:generateContent`,
      `${PROXY_URL}/api/anthropic`,
    ]);
  });

  it('reports Gemini-first error order when direct GEMINI_API_KEY and proxied Claude both fail', async () => {
    const fetchFn = vi.fn<typeof fetch>().mockImplementation(async (input) => {
      if (String(input).startsWith(GEMINI_API_BASE_URL)) {
        return new Response(JSON.stringify({ error: { message: 'Quota exceeded' } }), {
          status: 429,
        });
      }
      return new Response(JSON.stringify({ error: { message: 'Proxy overloaded' } }), {
        status: 529,
      });
    });

    await expect(
      requestChatTurnWithFallback(defaultParams(), { GEMINI_API_KEY: 'gem-key' }, fetchFn, PROXY_URL),
    ).rejects.toThrow(/Gemini failed.*Quota exceeded.*Claude fallback also failed.*Proxy overloaded/i);
  });

  it('falls back to proxied Gemini when direct ANTHROPIC_API_KEY fails and proxy is active', async () => {
    const calledUrls: string[] = [];
    const fetchFn = vi.fn<typeof fetch>().mockImplementation(async (input) => {
      const url = String(input);
      calledUrls.push(url);
      if (url === ANTHROPIC_API_URL) {
        return new Response(JSON.stringify({ error: { message: 'Overloaded' } }), {
          status: 529,
        });
      }
      expect(url).toBe(`${PROXY_URL}/api/gemini/${GEMINI_DEFAULT_MODEL}`);
      return makeGeminiResponse('Proxied Gemini fallback OK');
    });

    const result = await requestChatTurnWithFallback(
      defaultParams(),
      { ANTHROPIC_API_KEY: 'ant-key' },
      fetchFn,
      PROXY_URL,
    );

    expect(result).toEqual({ reply: 'Proxied Gemini fallback OK', patch: {} });
    expect(calledUrls).toEqual([
      ANTHROPIC_API_URL,
      `${PROXY_URL}/api/gemini/${GEMINI_DEFAULT_MODEL}`,
    ]);
  });

  it('uses proxied Claude first and proxied Gemini as fallback when no personal keys are set', async () => {
    const calledUrls: string[] = [];
    const fetchFn = vi.fn<typeof fetch>().mockImplementation(async (input) => {
      const url = String(input);
      calledUrls.push(url);
      if (url === `${PROXY_URL}/api/anthropic`) {
        return new Response(JSON.stringify({ error: { message: 'Proxy Claude down' } }), {
          status: 503,
        });
      }
      return makeGeminiResponse('Proxied Gemini OK');
    });

    const result = await requestChatTurnWithFallback(defaultParams(), {}, fetchFn, PROXY_URL);

    expect(result).toEqual({ reply: 'Proxied Gemini OK', patch: {} });
    expect(calledUrls).toEqual([
      `${PROXY_URL}/api/anthropic`,
      `${PROXY_URL}/api/gemini/${GEMINI_DEFAULT_MODEL}`,
    ]);
  });
});
