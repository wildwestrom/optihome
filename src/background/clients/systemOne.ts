import { buildProxyHeaders, normalizeProxyBaseUrl } from '../../shared/config/proxy';
import { isRecord } from '../../shared/guards';

export type SystemOneProvider = 'liquid' | 'jev';

export const DEFAULT_LIQUID_MODEL = 'd1.3-ultra';
export const DEFAULT_LIQUID_ENDPOINT = 'https://api.liquid.ai/decisions/v1/systemone';

export const DEFAULT_JEV_MODEL = 'jev-latest';
export const DEFAULT_JEV_ENDPOINT = 'https://api.typesafe.ai/v1/systemone';

export interface SystemOneChoiceQuestion {
  readonly instructions: string;
  readonly criteria: Readonly<Record<string, string>>;
}

export interface SystemOneChoiceRequest {
  readonly provider: SystemOneProvider;
  readonly apiKey: string;
  readonly proxyBaseUrl?: string;
  readonly model?: string;
  readonly state: unknown;
  readonly questions: Readonly<Record<string, SystemOneChoiceQuestion>>;
}

interface ProviderConfig {
  readonly endpoint: string;
  readonly model: string;
  readonly proxyPath: string;
  readonly label: string;
}

const PROVIDER_CONFIG: Readonly<Record<SystemOneProvider, ProviderConfig>> = {
  liquid: {
    endpoint: DEFAULT_LIQUID_ENDPOINT,
    model: DEFAULT_LIQUID_MODEL,
    proxyPath: '/api/liquid',
    label: 'Liquid',
  },
  jev: {
    endpoint: DEFAULT_JEV_ENDPOINT,
    model: DEFAULT_JEV_MODEL,
    proxyPath: '/api/jev',
    label: 'Jev',
  },
};

export async function requestSystemOneChoices(
  params: SystemOneChoiceRequest,
  fetchFn: typeof fetch = fetch,
): Promise<Record<string, string>> {
  const config = PROVIDER_CONFIG[params.provider];
  const apiKey = params.apiKey.trim();
  const proxy = normalizeProxyBaseUrl(params.proxyBaseUrl);
  const useProxy = !apiKey && Boolean(proxy);

  if (!apiKey && !useProxy) {
    throw new Error(`${config.label} API 키가 설정되지 않았습니다.`);
  }

  const questionEntries = Object.entries(params.questions);
  if (questionEntries.length === 0) {
    return {};
  }

  const wireQuestions: Record<string, unknown> = {};
  for (const [name, question] of questionEntries) {
    wireQuestions[name] = {
      type: 'choice',
      instructions: question.instructions,
      criteria: question.criteria,
    };
  }

  const url = useProxy ? `${proxy}${config.proxyPath}` : config.endpoint;
  const headers: Record<string, string> = useProxy
    ? buildProxyHeaders({
        'Content-Type': 'application/json',
        Accept: 'application/json',
      })
    : {
        'Content-Type': 'application/json',
        Accept: 'application/json',
        Authorization: `Bearer ${apiKey}`,
      };

  const response = await fetchFn(url, {
    method: 'POST',
    headers,
    body: JSON.stringify({
      model: params.model ?? config.model,
      state: params.state,
      questions: wireQuestions,
    }),
  });

  if (!response.ok) {
    const errorText = await response.text().catch(() => '');
    throw new Error(
      `${config.label} System One HTTP ${response.status}${errorText ? `: ${errorText.slice(0, 200)}` : ''}`,
    );
  }

  const payload: unknown = await response.json();
  if (!isRecord(payload) || !isRecord(payload.answers)) {
    throw new Error(`${config.label} 응답에 answers 객체가 없습니다.`);
  }

  const parsed: Record<string, string> = {};
  for (const [name, question] of questionEntries) {
    const rawAnswer = payload.answers[name];
    if (!isRecord(rawAnswer) || typeof rawAnswer.choice !== 'string') {
      throw new Error(`${config.label} 응답에 "${name}" 선택값이 없습니다.`);
    }
    const choice = rawAnswer.choice;
    if (!(choice in question.criteria)) {
      throw new Error(
        `${config.label}가 허용되지 않은 선택값 "${choice}"를 반환했습니다 (${name}).`,
      );
    }
    parsed[name] = choice;
  }

  return parsed;
}
