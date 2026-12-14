import type { CriteriaPatch } from '../domain/criteria';

export type ChatRole = 'user' | 'assistant';

export interface ChatHistoryEntry {
  readonly role: ChatRole;
  readonly content: string;
}

export interface ChatMessage extends ChatHistoryEntry {
  readonly id: string;
}

export interface ChatTurnResult {
  readonly reply: string;
  readonly patch: CriteriaPatch;
}
