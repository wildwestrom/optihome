import type { ChatTurnResult } from '../../shared/chat/types';
import type { ViewportSnapshot } from '../../shared/chat/viewportSnapshot';
import { buildProxyHeaders, normalizeProxyBaseUrl } from '../../shared/config/proxy';
import { PRIORITIES, TRANSPORT_MODES } from '../../shared/domain/commute';
import type { SearchCriteria } from '../../shared/domain/criteria';
import { DEALS, HOUSING_TYPES } from '../../shared/domain/housing';
import { isRecord } from '../../shared/guards';
import {
  CHAT_REPLY_SCHEMA_DESCRIPTION,
  type ChatTurnRequestParams,
  buildChatSystemInstruction,
} from './chatPrompt';
import { CriteriaPatchParseError, parseCriteriaPatch } from './criteriaPatchParser';

export { parseCriteriaPatch };

export const GEMINI_API_BASE_URL = 'https://generativelanguage.googleapis.com/v1beta/models';
export const GEMINI_DEFAULT_MODEL = 'gemini-4-hydrogen';

export class GeminiError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'GeminiError';
  }
}

export type GeminiChatTurnParams = ChatTurnRequestParams;

export interface GeminiContentPart {
  readonly text: string;
}

export interface GeminiContent {
  readonly role: 'user' | 'model';
  readonly parts: readonly GeminiContentPart[];
}

export interface GeminiRequestBody {
  readonly systemInstruction: {
    readonly parts: readonly GeminiContentPart[];
  };
  readonly contents: readonly GeminiContent[];
  readonly generationConfig: {
    readonly responseMimeType: 'application/json';
    readonly responseSchema: Record<string, unknown>;
    readonly temperature: number;
  };
}

export interface GeminiHttpRequest {
  readonly url: string;
  readonly headers: Record<string, string>;
  readonly body: GeminiRequestBody;
}

const FIELD_PATCH_KIND_ENUM = ['keep', 'set', 'clear'] as const;

function numberFieldPatchSchema(description: string): Record<string, unknown> {
  return {
    type: 'OBJECT',
    description,
    properties: {
      kind: { type: 'STRING', enum: [...FIELD_PATCH_KIND_ENUM] },
      value: { type: 'INTEGER', nullable: true },
    },
    required: ['kind'],
  };
}

export const GEMINI_RESPONSE_SCHEMA: Record<string, unknown> = {
  type: 'OBJECT',
  properties: {
    reply: {
      type: 'STRING',
      description: CHAT_REPLY_SCHEMA_DESCRIPTION,
    },
    patch: {
      type: 'OBJECT',
      description:
        '현재 SearchCriteria에 적용할 점진적 CriteriaPatch. 변경하지 않을 필드는 생략하거나 kind="keep"을 사용하세요.',
      properties: {
        housingTypes: {
          type: 'OBJECT',
          properties: {
            kind: { type: 'STRING', enum: [...FIELD_PATCH_KIND_ENUM] },
            value: {
              type: 'ARRAY',
              nullable: true,
              items: { type: 'STRING', enum: [...HOUSING_TYPES] },
            },
          },
          required: ['kind'],
        },
        deals: {
          type: 'OBJECT',
          properties: {
            kind: { type: 'STRING', enum: [...FIELD_PATCH_KIND_ENUM] },
            value: {
              type: 'ARRAY',
              nullable: true,
              items: { type: 'STRING', enum: [...DEALS] },
            },
          },
          required: ['kind'],
        },
        budget: {
          type: 'OBJECT',
          properties: {
            maxSale: numberFieldPatchSchema('최대 매매가(만원 단위 정수).'),
            maxDeposit: numberFieldPatchSchema('최대 전세/월세 보증금(만원 단위 정수).'),
            maxMonthlyRent: numberFieldPatchSchema('최대 월세(만원 단위 정수).'),
          },
          required: ['maxSale', 'maxDeposit', 'maxMonthlyRent'],
        },
        minFloorSpace: numberFieldPatchSchema('최소 전용면적(㎡ 단위 정수).'),
        maxFloorSpace: numberFieldPatchSchema('최대 전용면적(㎡ 단위 정수).'),
        commutes: {
          type: 'OBJECT',
          properties: {
            clearAll: { type: 'BOOLEAN' },
            removeLabels: {
              type: 'ARRAY',
              items: { type: 'STRING' },
            },
            upserts: {
              type: 'ARRAY',
              items: {
                type: 'OBJECT',
                properties: {
                  label: { type: 'STRING' },
                  maxTravelMinutes: { type: 'INTEGER' },
                  priority: { type: 'STRING', enum: [...PRIORITIES] },
                  transportMode: { type: 'STRING', enum: [...TRANSPORT_MODES] },
                },
                required: ['label', 'maxTravelMinutes', 'priority', 'transportMode'],
              },
            },
          },
          required: ['clearAll', 'removeLabels', 'upserts'],
        },
        hideTraps: {
          type: 'BOOLEAN',
          nullable: true,
          description:
            '사용자가 함정 매물을 숨기거나 다시 표시해 달라고 명시적으로 요청한 경우에만 true/false를 설정하고, 그 외에는 null.',
        },
      },
      required: [
        'housingTypes',
        'deals',
        'budget',
        'minFloorSpace',
        'maxFloorSpace',
        'commutes',
        'hideTraps',
      ],
    },
  },
  required: ['reply', 'patch'],
};

export function buildGeminiSystemInstruction(
  currentCriteria: SearchCriteria,
  viewportSnapshot?: ViewportSnapshot,
): string {
  return buildChatSystemInstruction(currentCriteria, viewportSnapshot);
}

export function buildGeminiRequest(
  params: GeminiChatTurnParams,
  apiKey: string,
  proxyBaseUrl?: string,
): GeminiHttpRequest {
  const cleanedKey = apiKey.trim();
  const proxy = normalizeProxyBaseUrl(proxyBaseUrl);
  if (!cleanedKey && !proxy) {
    throw new GeminiError(
      'Missing Gemini API key (GEMINI_API_KEY). Configure it in Settings.',
    );
  }

  const userMessage = params.userMessage.trim();
  if (!userMessage) {
    throw new GeminiError('Message must not be empty.');
  }

  const model = params.model?.trim() || GEMINI_DEFAULT_MODEL;
  const contents: GeminiContent[] = [
    ...params.history.map((entry) => ({
      role: (entry.role === 'assistant' ? 'model' : 'user') as 'user' | 'model',
      parts: [{ text: entry.content }],
    })),
    {
      role: 'user',
      parts: [{ text: userMessage }],
    },
  ];

  const useProxy = !cleanedKey && Boolean(proxy);
  return {
    url: useProxy
      ? `${proxy}/api/gemini/${encodeURIComponent(model)}`
      : `${GEMINI_API_BASE_URL}/${encodeURIComponent(model)}:generateContent`,
    headers: useProxy
      ? buildProxyHeaders({ 'Content-Type': 'application/json' })
      : {
          'Content-Type': 'application/json',
          'x-goog-api-key': cleanedKey,
        },
    body: {
      systemInstruction: {
        parts: [
          {
            text: buildGeminiSystemInstruction(
              params.currentCriteria,
              params.viewportSnapshot,
            ),
          },
        ],
      },
      contents,
      generationConfig: {
        responseMimeType: 'application/json',
        responseSchema: GEMINI_RESPONSE_SCHEMA,
        temperature: 0.2,
      },
    },
  };
}

function stripCodeFences(raw: string): string {
  const trimmed = raw.trim();
  const fenced = trimmed.match(/^```(?:json)?\s*([\s\S]*?)\s*```$/i);
  return fenced?.[1] ? fenced[1].trim() : trimmed;
}

export function parseGeminiChatResponse(payload: unknown): ChatTurnResult {
  if (!isRecord(payload)) {
    throw new GeminiError('Gemini returned an invalid JSON payload.');
  }

  const candidates = payload.candidates;
  if (!Array.isArray(candidates) || candidates.length === 0) {
    throw new GeminiError('Gemini returned no response candidates.');
  }

  const first = candidates[0];
  if (!isRecord(first) || !isRecord(first.content) || !Array.isArray(first.content.parts)) {
    throw new GeminiError('Gemini response candidate is missing content parts.');
  }

  const textPart = first.content.parts.find(
    (part) => isRecord(part) && typeof part.text === 'string' && part.text.trim().length > 0,
  );
  if (!isRecord(textPart) || typeof textPart.text !== 'string') {
    throw new GeminiError('Gemini returned an empty response.');
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(stripCodeFences(textPart.text));
  } catch {
    throw new GeminiError('Gemini returned non-JSON structured output.');
  }

  if (!isRecord(parsed)) {
    throw new GeminiError('Gemini structured output must be a JSON object.');
  }

  const reply = typeof parsed.reply === 'string' ? parsed.reply.trim() : '';
  if (!reply) {
    throw new GeminiError('Gemini structured output is missing a non-empty "reply".');
  }

  try {
    const patch = parseCriteriaPatch(parsed.patch);
    return { reply, patch };
  } catch (err) {
    if (err instanceof CriteriaPatchParseError) {
      throw new GeminiError(err.message);
    }
    throw err;
  }
}

export async function requestGeminiChatTurn(
  params: GeminiChatTurnParams,
  apiKey: string,
  fetchFn: typeof fetch = fetch,
  proxyBaseUrl?: string,
): Promise<ChatTurnResult> {
  const req = buildGeminiRequest(params, apiKey, proxyBaseUrl);

  let response: Response;
  try {
    response = await fetchFn(req.url, {
      method: 'POST',
      headers: req.headers,
      body: JSON.stringify(req.body),
    });
  } catch (err) {
    const detail = err instanceof Error ? err.message : String(err);
    throw new GeminiError(`Gemini API request failed: ${detail}`);
  }

  if (!response.ok) {
    let detail = '';
    try {
      const errBody = await response.json();
      if (
        isRecord(errBody) &&
        isRecord(errBody.error) &&
        typeof errBody.error.message === 'string'
      ) {
        detail = `: ${errBody.error.message}`;
      }
    } catch {
      // Ignore non-JSON error body
    }
    throw new GeminiError(
      `Gemini API HTTP ${response.status} ${response.statusText}${detail}`.trim(),
    );
  }

  let data: unknown;
  try {
    data = await response.json();
  } catch {
    throw new GeminiError('Gemini API returned invalid JSON.');
  }

  return parseGeminiChatResponse(data);
}
