import type { ChatTurnResult } from '../../shared/chat/types';
import type { ApiKeys } from '../../shared/config/apiKeys';
import { normalizeProxyBaseUrl } from '../../shared/config/proxy';
import { requestAnthropicChatTurn } from '../clients/anthropic';
import type { ChatTurnRequestParams } from '../clients/chatPrompt';
import { requestGeminiChatTurn } from '../clients/gemini';

export async function requestChatTurnWithFallback(
  params: ChatTurnRequestParams,
  keys: ApiKeys,
  fetchFn: typeof fetch = fetch,
  proxyBaseUrl?: string,
): Promise<ChatTurnResult> {
  const geminiKey = keys.GEMINI_API_KEY?.trim() ?? '';
  const anthropicKey = keys.ANTHROPIC_API_KEY?.trim() ?? '';
  const proxy = normalizeProxyBaseUrl(proxyBaseUrl);

  const canUseGemini = Boolean(geminiKey || proxy);
  const canUseAnthropic = Boolean(anthropicKey || proxy);

  if (!canUseGemini && !canUseAnthropic) {
    throw new Error(
      'Missing LLM API key (GEMINI_API_KEY or ANTHROPIC_API_KEY). Configure at least one in Settings.',
    );
  }

  let geminiError: unknown;
  if (canUseGemini) {
    try {
      return await requestGeminiChatTurn(params, geminiKey, fetchFn, proxy);
    } catch (err) {
      geminiError = err;
      if (!canUseAnthropic) {
        throw err;
      }
    }
  }

  try {
    return await requestAnthropicChatTurn(params, anthropicKey, fetchFn, proxy);
  } catch (anthropicErr) {
    if (geminiError) {
      const gMsg = geminiError instanceof Error ? geminiError.message : String(geminiError);
      const aMsg = anthropicErr instanceof Error ? anthropicErr.message : String(anthropicErr);
      throw new Error(`Gemini failed (${gMsg}); Claude fallback also failed (${aMsg})`);
    }
    throw anthropicErr;
  }
}
