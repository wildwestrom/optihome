import type { ChatHistoryEntry, ChatTurnResult } from '../../shared/chat/types';
import { PRIORITIES, TRANSPORT_MODES } from '../../shared/domain/commute';
import type { SearchCriteria } from '../../shared/domain/criteria';
import { DEALS, HOUSING_TYPES } from '../../shared/domain/housing';
import { isRecord } from '../../shared/guards';
import { CriteriaPatchParseError, parseCriteriaPatch } from './criteriaPatchParser';

export { parseCriteriaPatch };

export const GEMINI_API_BASE_URL = 'https://generativelanguage.googleapis.com/v1beta/models';
export const GEMINI_DEFAULT_MODEL = 'gemini-2.5-flash';

export class GeminiError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'GeminiError';
  }
}

export interface GeminiChatTurnParams {
  readonly userMessage: string;
  readonly history: readonly ChatHistoryEntry[];
  readonly currentCriteria: SearchCriteria;
  readonly model?: string;
}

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
      description:
        'Concise conversational reply in the same language as the user (Korean or English), summarizing applied filter changes or asking a brief clarifying question only when essential criteria are missing or ambiguous.',
    },
    patch: {
      type: 'OBJECT',
      description:
        'Incremental CriteriaPatch to apply to current SearchCriteria. Omit unchanged fields or use kind="keep".',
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
            maxSale: numberFieldPatchSchema('Maximum sale price in manwon (10,000 KRW).'),
            maxDeposit: numberFieldPatchSchema(
              'Maximum jeonse/wolse deposit in manwon (10,000 KRW).',
            ),
            maxMonthlyRent: numberFieldPatchSchema(
              'Maximum wolse monthly rent in manwon (10,000 KRW).',
            ),
          },
        },
        minFloorSpace: numberFieldPatchSchema(
          'Minimum exclusive floor area in square meters (㎡).',
        ),
        maxFloorSpace: numberFieldPatchSchema(
          'Maximum exclusive floor area in square meters (㎡).',
        ),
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
        },
        hideTraps: {
          type: 'BOOLEAN',
          nullable: true,
          description:
            'Set true/false only if the user explicitly asks to hide or show trapped listings; otherwise null.',
        },
      },
    },
  },
  required: ['reply', 'patch'],
};

export function buildGeminiSystemInstruction(currentCriteria: SearchCriteria): string {
  return [
    'You are OptiHome, a concise conversational housing search assistant embedded on Naver Land (fin.land.naver.com).',
    'Understand both Korean and English user requests and reply in the same language the user used.',
    '',
    "Your job is to return a JSON object with `reply` and `patch` (an incremental `CriteriaPatch`) that updates the user's active `SearchCriteria`:",
    '- Only modify fields the user asked to change or clear. Leave unmentioned fields omitted or with `kind: "keep"`.',
    '- Use `kind: "clear"` when the user explicitly removes a filter.',
    '- Prices (`maxSale`, `maxDeposit`, `maxMonthlyRent`) are integers in manwon (만원, 10,000 KRW). Examples: 5억 = 50000, 3억 5천 = 35000, 100만원 = 100.',
    '- Floor space (`minFloorSpace`, `maxFloorSpace`) is an integer in square meters (㎡, exclusive area / 전용면적). If the user speaks in pyeong (평), convert with 1평 ≈ 3.3㎡ (rounded).',
    '- `housingTypes`: `apartment` (아파트), `villa` (빌라/연립/다세대), `officetel` (오피스텔), `house` (단독/다가구).',
    '- `deals`: `sale` (매매), `jeonse` (전세), `wolse` (월세).',
    '- `commutes`: use geocodable Korean destination names for `label` (e.g., "강남역", "판교역", "서울역"). Use `priority: "required"` for must-have commute limits (dims listings outside the zone) and `priority: "preferred"` for nice-to-have visual overlays. Default `transportMode` to `"publicTransit"` unless driving/walking/cycling is requested.',
    '- Keep `reply` brief (1-2 sentences). Ask a short clarifying follow-up only when essential criteria are missing or ambiguous.',
    '',
    'Current active SearchCriteria (already synced with the page URL):',
    JSON.stringify(currentCriteria),
  ].join('\n');
}

export function buildGeminiRequest(
  params: GeminiChatTurnParams,
  apiKey: string,
): GeminiHttpRequest {
  const cleanedKey = apiKey.trim();
  if (!cleanedKey) {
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

  return {
    url: `${GEMINI_API_BASE_URL}/${encodeURIComponent(model)}:generateContent`,
    headers: {
      'Content-Type': 'application/json',
      'x-goog-api-key': cleanedKey,
    },
    body: {
      systemInstruction: {
        parts: [{ text: buildGeminiSystemInstruction(params.currentCriteria) }],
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
): Promise<ChatTurnResult> {
  const req = buildGeminiRequest(params, apiKey);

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
