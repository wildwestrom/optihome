import type { ChatTurnResult } from '../../shared/chat/types';
import type { ApiKeys } from '../../shared/config/apiKeys';
import { normalizeProxyBaseUrl } from '../../shared/config/proxy';
import { requestAnthropicChatTurn } from '../clients/anthropic';
import type { ChatTurnRequestParams } from '../clients/chatPrompt';
import { requestGeminiChatTurn } from '../clients/gemini';

interface ChatProviderSpec {
  readonly label: 'Claude' | 'Gemini';
  readonly apiKey: string;
  readonly call: (apiKey: string) => Promise<ChatTurnResult>;
}

export async function requestChatTurnWithFallback(
  params: ChatTurnRequestParams,
  keys: ApiKeys,
  fetchFn: typeof fetch = fetch,
  proxyBaseUrl?: string,
): Promise<ChatTurnResult> {
  const proxy = normalizeProxyBaseUrl(proxyBaseUrl);

  const providers: readonly ChatProviderSpec[] = [
    {
      label: 'Claude',
      apiKey: keys.ANTHROPIC_API_KEY?.trim() ?? '',
      call: (apiKey) => requestAnthropicChatTurn(params, apiKey, fetchFn, proxy),
    },
    {
      label: 'Gemini',
      apiKey: keys.GEMINI_API_KEY?.trim() ?? '',
      call: (apiKey) => requestGeminiChatTurn(params, apiKey, fetchFn, proxy),
    },
  ];

  const directAttempts = providers.filter((p) => Boolean(p.apiKey));
  const proxyAttempts = proxy ? providers.filter((p) => !p.apiKey) : [];
  const [primary, fallback] = [...directAttempts, ...proxyAttempts];

  if (!primary) {
    throw new Error(
      'Missing LLM API key (ANTHROPIC_API_KEY or GEMINI_API_KEY). Configure at least one in Settings.',
    );
  }

  let primaryError: unknown;
  try {
    return await primary.call(primary.apiKey);
  } catch (err) {
    primaryError = err;
    if (!fallback) {
      throw err;
    }
  }

  try {
    return await fallback.call(fallback.apiKey);
  } catch (fallbackErr) {
    const primaryMsg = primaryError instanceof Error ? primaryError.message : String(primaryError);
    const fallbackMsg = fallbackErr instanceof Error ? fallbackErr.message : String(fallbackErr);
    throw new Error(
      `${primary.label} failed (${primaryMsg}); ${fallback.label} fallback also failed (${fallbackMsg})`,
    );
  }
}
