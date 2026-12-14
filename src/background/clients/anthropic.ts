import type { ChatTurnResult } from '../../shared/chat/types';
import { PRIORITIES, TRANSPORT_MODES } from '../../shared/domain/commute';
import { DEALS, HOUSING_TYPES } from '../../shared/domain/housing';
import { isRecord } from '../../shared/guards';
import { type ChatTurnRequestParams, buildChatSystemInstruction } from './chatPrompt';
import { CriteriaPatchParseError, parseCriteriaPatch } from './criteriaPatchParser';

export const ANTHROPIC_API_URL = 'https://api.anthropic.com/v1/messages';
export const ANTHROPIC_DEFAULT_MODEL = 'claude-haiku-5-5';
export const ANTHROPIC_API_VERSION = '2023-06-01';
export const ANTHROPIC_TOOL_NAME = 'update_search_criteria';

export class AnthropicError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'AnthropicError';
  }
}

export interface AnthropicMessage {
  readonly role: 'user' | 'assistant';
  readonly content: string;
}

export interface AnthropicRequestBody {
  readonly model: string;
  readonly max_tokens: number;
  readonly system: string;
  readonly messages: readonly AnthropicMessage[];
  readonly tools: readonly [
    {
      readonly name: typeof ANTHROPIC_TOOL_NAME;
      readonly description: string;
      readonly input_schema: Record<string, unknown>;
    },
  ];
  readonly tool_choice: {
    readonly type: 'tool';
    readonly name: typeof ANTHROPIC_TOOL_NAME;
  };
}

export interface AnthropicHttpRequest {
  readonly url: string;
  readonly headers: Record<string, string>;
  readonly body: AnthropicRequestBody;
}

const FIELD_PATCH_KIND_ENUM = ['keep', 'set', 'clear'] as const;

function numberFieldPatchSchema(description: string): Record<string, unknown> {
  return {
    type: 'object',
    description,
    properties: {
      kind: { type: 'string', enum: [...FIELD_PATCH_KIND_ENUM] },
      value: { type: ['integer', 'null'] },
    },
    required: ['kind'],
  };
}

export const ANTHROPIC_TOOL_INPUT_SCHEMA: Record<string, unknown> = {
  type: 'object',
  properties: {
    reply: {
      type: 'string',
      description:
        'Concise conversational reply in the same language as the user (Korean or English), summarizing applied filter changes or asking a brief clarifying question only when essential criteria are missing or ambiguous.',
    },
    patch: {
      type: 'object',
      description:
        'Incremental CriteriaPatch to apply to current SearchCriteria. Omit unchanged fields or use kind="keep".',
      properties: {
        housingTypes: {
          type: 'object',
          properties: {
            kind: { type: 'string', enum: [...FIELD_PATCH_KIND_ENUM] },
            value: {
              type: ['array', 'null'],
              items: { type: 'string', enum: [...HOUSING_TYPES] },
            },
          },
          required: ['kind'],
        },
        deals: {
          type: 'object',
          properties: {
            kind: { type: 'string', enum: [...FIELD_PATCH_KIND_ENUM] },
            value: {
              type: ['array', 'null'],
              items: { type: 'string', enum: [...DEALS] },
            },
          },
          required: ['kind'],
        },
        budget: {
          type: 'object',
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
          type: 'object',
          properties: {
            clearAll: { type: 'boolean' },
            removeLabels: {
              type: 'array',
              items: { type: 'string' },
            },
            upserts: {
              type: 'array',
              items: {
                type: 'object',
                properties: {
                  label: { type: 'string' },
                  maxTravelMinutes: { type: 'integer' },
                  priority: { type: 'string', enum: [...PRIORITIES] },
                  transportMode: { type: 'string', enum: [...TRANSPORT_MODES] },
                },
                required: ['label', 'maxTravelMinutes', 'priority', 'transportMode'],
              },
            },
          },
        },
        hideTraps: {
          type: ['boolean', 'null'],
          description:
            'Set true/false only if the user explicitly asks to hide or show trapped listings; otherwise null.',
        },
      },
    },
  },
  required: ['reply', 'patch'],
};

export function buildAnthropicRequest(
  params: ChatTurnRequestParams,
  apiKey: string,
): AnthropicHttpRequest {
  const cleanedKey = apiKey.trim();
  if (!cleanedKey) {
    throw new AnthropicError(
      'Missing Anthropic API key (ANTHROPIC_API_KEY). Configure it in Settings.',
    );
  }

  const userMessage = params.userMessage.trim();
  if (!userMessage) {
    throw new AnthropicError('Message must not be empty.');
  }

  const model = params.model?.trim() || ANTHROPIC_DEFAULT_MODEL;
  const messages: AnthropicMessage[] = [
    ...params.history.map((entry) => ({
      role: entry.role,
      content: entry.content,
    })),
    {
      role: 'user',
      content: userMessage,
    },
  ];

  return {
    url: ANTHROPIC_API_URL,
    headers: {
      'Content-Type': 'application/json',
      'x-api-key': cleanedKey,
      'anthropic-version': ANTHROPIC_API_VERSION,
      'anthropic-dangerous-direct-browser-access': 'true',
    },
    body: {
      model,
      max_tokens: 1024,
      system: buildChatSystemInstruction(params.currentCriteria),
      messages,
      tools: [
        {
          name: ANTHROPIC_TOOL_NAME,
          description:
            'Reply concisely to the user and emit an incremental CriteriaPatch updating their active SearchCriteria.',
          input_schema: ANTHROPIC_TOOL_INPUT_SCHEMA,
        },
      ],
      tool_choice: {
        type: 'tool',
        name: ANTHROPIC_TOOL_NAME,
      },
    },
  };
}

export function parseAnthropicChatResponse(payload: unknown): ChatTurnResult {
  if (!isRecord(payload)) {
    throw new AnthropicError('Anthropic returned an invalid JSON payload.');
  }

  const content = payload.content;
  if (!Array.isArray(content) || content.length === 0) {
    throw new AnthropicError('Anthropic returned no content blocks.');
  }

  const toolUse = content.find(
    (block) =>
      isRecord(block) &&
      block.type === 'tool_use' &&
      block.name === ANTHROPIC_TOOL_NAME &&
      isRecord(block.input),
  );
  if (!isRecord(toolUse) || !isRecord(toolUse.input)) {
    throw new AnthropicError('Anthropic response did not invoke update_search_criteria.');
  }

  const reply = typeof toolUse.input.reply === 'string' ? toolUse.input.reply.trim() : '';
  if (!reply) {
    throw new AnthropicError('Anthropic structured output is missing a non-empty "reply".');
  }

  try {
    const patch = parseCriteriaPatch(toolUse.input.patch);
    return { reply, patch };
  } catch (err) {
    if (err instanceof CriteriaPatchParseError) {
      throw new AnthropicError(err.message);
    }
    throw err;
  }
}

export async function requestAnthropicChatTurn(
  params: ChatTurnRequestParams,
  apiKey: string,
  fetchFn: typeof fetch = fetch,
): Promise<ChatTurnResult> {
  const req = buildAnthropicRequest(params, apiKey);

  let response: Response;
  try {
    response = await fetchFn(req.url, {
      method: 'POST',
      headers: req.headers,
      body: JSON.stringify(req.body),
    });
  } catch (err) {
    const detail = err instanceof Error ? err.message : String(err);
    throw new AnthropicError(`Anthropic API request failed: ${detail}`);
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
    throw new AnthropicError(
      `Anthropic API HTTP ${response.status} ${response.statusText}${detail}`.trim(),
    );
  }

  let data: unknown;
  try {
    data = await response.json();
  } catch {
    throw new AnthropicError('Anthropic API returned invalid JSON.');
  }

  return parseAnthropicChatResponse(data);
}
