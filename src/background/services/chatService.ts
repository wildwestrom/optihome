import type { ChatTurnResult } from '../../shared/chat/types';
import type { ApiKeys } from '../../shared/config/apiKeys';
import { requestAnthropicChatTurn } from '../clients/anthropic';
import type { ChatTurnRequestParams } from '../clients/chatPrompt';
import { requestGeminiChatTurn } from '../clients/gemini';

export async function requestChatTurnWithFallback(
  params: ChatTurnRequestParams,
  keys: ApiKeys,
  fetchFn: typeof fetch = fetch,
): Promise<ChatTurnResult> {
  const geminiKey = keys.GEMINI_API_KEY?.trim() ?? '';
  const anthropicKey = keys.ANTHROPIC_API_KEY?.trim() ?? '';

  if (!geminiKey && !anthropicKey) {
    throw new Error(
      'Missing LLM API key (GEMINI_API_KEY or ANTHROPIC_API_KEY). Configure at least one in Settings.',
    );
  }

  let geminiError: unknown;
  if (geminiKey) {
    try {
      return await requestGeminiChatTurn(params, geminiKey, fetchFn);
    } catch (err) {
      geminiError = err;
      if (!anthropicKey) {
        throw err;
      }
    }
  }

  try {
    return await requestAnthropicChatTurn(params, anthropicKey, fetchFn);
  } catch (anthropicErr) {
    if (geminiError) {
      const gMsg = geminiError instanceof Error ? geminiError.message : String(geminiError);
      const aMsg = anthropicErr instanceof Error ? anthropicErr.message : String(anthropicErr);
      throw new Error(`Gemini failed (${gMsg}); Claude fallback also failed (${aMsg})`);
    }
    throw anthropicErr;
  }
}
