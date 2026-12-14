import { type FormEvent, useEffect, useRef, useState } from 'react';
import type { ChatHistoryEntry, ChatMessage } from '../../shared/chat/types';
import {
  type CriteriaPatch,
  type SearchCriteria,
  applyCriteriaPatch,
  createEmptySearchCriteria,
} from '../../shared/domain/criteria';
import { buildCriteriaChips } from '../../shared/domain/criteriaChips';
import type { PongWorkerResponse } from '../../shared/messaging/protocol';
import type {
  ChatTurnExecutionResult,
  ChatTurnParams,
  CriteriaChangeResult,
} from '../coordinator';

export interface ChatBubbleProps {
  readonly onSendMessage?: (params: ChatTurnParams) => Promise<ChatTurnExecutionResult>;
  readonly onApplyCriteriaPatch?: (
    patch: CriteriaPatch,
    currentCriteria: SearchCriteria,
  ) => Promise<CriteriaChangeResult>;
  readonly onSyncCriteriaFromUrl?: (existing?: SearchCriteria) => SearchCriteria;
  readonly onCheckConnection: () => Promise<PongWorkerResponse>;
  readonly onOpenSettings: () => Promise<void>;
}

export function ChatBubble({
  onSendMessage,
  onApplyCriteriaPatch,
  onSyncCriteriaFromUrl,
  onCheckConnection,
  onOpenSettings,
}: ChatBubbleProps) {
  const [isOpen, setIsOpen] = useState(false);
  const [criteria, setCriteria] = useState<SearchCriteria>(() =>
    onSyncCriteriaFromUrl ? onSyncCriteriaFromUrl() : createEmptySearchCriteria(),
  );
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState('');
  const [sending, setSending] = useState(false);
  const [updatingCriteria, setUpdatingCriteria] = useState(false);
  const [requiredIntersectionEmpty, setRequiredIntersectionEmpty] = useState(false);
  const [status, setStatus] = useState<PongWorkerResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);

  const messageCounterRef = useRef(0);
  const messagesEndRef = useRef<HTMLDivElement | null>(null);

  const nextMessageId = (): string => {
    messageCounterRef.current += 1;
    return `msg-${messageCounterRef.current}`;
  };

  useEffect(() => {
    if (isOpen && onSyncCriteriaFromUrl) {
      setCriteria((prev) => onSyncCriteriaFromUrl(prev));
    }
  }, [isOpen, onSyncCriteriaFromUrl]);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView?.({ behavior: 'smooth' });
  }, [messages, sending]);

  const chips = buildCriteriaChips(criteria);
  const isBusy = sending || updatingCriteria;

  const handleCheck = async () => {
    setChecking(true);
    setError(null);
    try {
      const result = await onCheckConnection();
      setStatus(result);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setChecking(false);
    }
  };

  const handleOpenSettings = async () => {
    setError(null);
    try {
      await onOpenSettings();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const applyCriteriaOutcome = (result: CriteriaChangeResult) => {
    setCriteria(result.nextCriteria);
    if (result.commuteResult) {
      setRequiredIntersectionEmpty(result.commuteResult.overlay.requiredIntersectionEmpty);
    } else if (result.nextCriteria.commutes.length === 0) {
      setRequiredIntersectionEmpty(false);
    }
    if (result.commuteError) {
      setError(result.commuteError);
    }
  };

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmed = input.trim();
    if (!trimmed || isBusy || !onSendMessage) {
      return;
    }

    const history: ChatHistoryEntry[] = messages.map((m) => ({
      role: m.role,
      content: m.content,
    }));
    const userMsg: ChatMessage = {
      id: nextMessageId(),
      role: 'user',
      content: trimmed,
    };

    setMessages((prev) => [...prev, userMsg]);
    setInput('');
    setSending(true);
    setError(null);

    try {
      const result = await onSendMessage({
        userMessage: trimmed,
        history,
        currentCriteria: criteria,
      });
      applyCriteriaOutcome(result);
      setMessages((prev) => [
        ...prev,
        {
          id: nextMessageId(),
          role: 'assistant',
          content: result.reply,
        },
      ]);
    } catch (err) {
      // Roll back the failed user turn so conversation history never contains
      // orphaned consecutive user entries, and restore the draft for easy retry.
      setMessages((prev) => prev.filter((msg) => msg.id !== userMsg.id));
      setInput(trimmed);
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSending(false);
    }
  };

  const handleApplyPatch = async (patch: CriteriaPatch) => {
    if (isBusy) {
      return;
    }
    setError(null);

    if (!onApplyCriteriaPatch) {
      setCriteria((prev) => applyCriteriaPatch(patch, prev));
      return;
    }

    setUpdatingCriteria(true);
    try {
      const result = await onApplyCriteriaPatch(patch, criteria);
      applyCriteriaOutcome(result);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setUpdatingCriteria(false);
    }
  };

  return (
    <div className="optihome-widget">
      {isOpen && (
        <section
          className="optihome-panel"
          role="dialog"
          aria-label="OptiHome Assistant"
        >
          <header className="optihome-header">
            <div className="optihome-brand">
              <span className="optihome-dot" aria-hidden="true" />
              <span className="optihome-title">OptiHome</span>
            </div>
            <div className="optihome-header-actions">
              <button
                type="button"
                className="optihome-icon-btn"
                onClick={() => void handleOpenSettings()}
              >
                Settings
              </button>
              <button
                type="button"
                className="optihome-icon-btn"
                aria-label="Collapse OptiHome"
                onClick={() => setIsOpen(false)}
              >
                ✕
              </button>
            </div>
          </header>

          <div className="optihome-controls">
            <div className="optihome-controls-row">
              <span className="optihome-controls-label">Active filters</span>
              <label className="optihome-toggle">
                <input
                  type="checkbox"
                  checked={criteria.hideTraps}
                  disabled={isBusy}
                  onChange={(e) => void handleApplyPatch({ hideTraps: e.target.checked })}
                />
                <span>Hide traps</span>
              </label>
            </div>

            {chips.length > 0 ? (
              <ul className="optihome-chips" aria-label="Active search criteria">
                {chips.map((chip) => (
                  <li key={chip.id} className={`optihome-chip optihome-chip-${chip.kind}`}>
                    <span className="optihome-chip-label">{chip.label}</span>
                    <button
                      type="button"
                      className="optihome-chip-remove"
                      aria-label={`Remove ${chip.label}`}
                      disabled={isBusy}
                      onClick={() => void handleApplyPatch(chip.removePatch)}
                    >
                      ×
                    </button>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="optihome-chips-empty">
                No active filters yet. Tell OptiHome your budget, area, or commute.
              </p>
            )}

            {requiredIntersectionEmpty && (
              <div className="optihome-notice" role="status">
                No overlap exists between your required commute zones. Try relaxing a travel time or switching one to preferred.
              </div>
            )}
          </div>

          <div className="optihome-messages" aria-live="polite">
            {messages.length === 0 ? (
              <p className="optihome-intro">
                Ask in Korean or English — e.g. &ldquo;강남역 30분 이내 아파트 전세 5억 이하&rdquo;
                or &ldquo;Officetel wolse under 80만 within 25 min of Pangyo&rdquo;.
              </p>
            ) : (
              messages.map((msg) => (
                <div
                  key={msg.id}
                  className={`optihome-msg optihome-msg-${msg.role}`}
                >
                  {msg.content}
                </div>
              ))
            )}
            {sending && (
              <div className="optihome-msg optihome-msg-assistant optihome-msg-loading">
                Updating filters &amp; map…
              </div>
            )}
            <div ref={messagesEndRef} />
          </div>

          {error && (
            <div className="optihome-error" role="alert">
              <span className="optihome-error-text">{error}</span>
              <button
                type="button"
                className="optihome-error-link"
                onClick={() => void handleOpenSettings()}
              >
                Open Settings
              </button>
            </div>
          )}

          <form className="optihome-composer" onSubmit={(e) => void handleSubmit(e)}>
            <input
              type="text"
              className="optihome-input"
              aria-label="Ask OptiHome"
              placeholder="예: 강남역 30분 전세 4억 이하..."
              value={input}
              disabled={isBusy || !onSendMessage}
              onChange={(e) => setInput(e.target.value)}
            />
            <button
              type="submit"
              className="optihome-send-btn"
              disabled={isBusy || !onSendMessage || input.trim().length === 0}
            >
              {sending ? '…' : 'Send'}
            </button>
          </form>

          <footer className="optihome-footer">
            <button
              type="button"
              className="optihome-link-btn"
              disabled={checking}
              onClick={() => void handleCheck()}
            >
              {checking ? 'Checking…' : 'Verify Connection'}
            </button>

            {status && (
              <dl className="optihome-status-list">
                <div className="optihome-status-row">
                  <dt>Worker: Ready</dt>
                  <dd className="optihome-badge optihome-badge-ok">OK</dd>
                </div>
                <div className="optihome-status-row">
                  <dt>
                    MAIN Bridge: {status.bridgeStatus.ok ? 'Connected' : 'Unavailable'}
                  </dt>
                  <dd
                    className={`optihome-badge ${
                      status.bridgeStatus.ok ? 'optihome-badge-ok' : 'optihome-badge-warn'
                    }`}
                  >
                    {status.bridgeStatus.ok ? 'OK' : 'ERR'}
                  </dd>
                </div>
                <div className="optihome-status-row">
                  <dt>
                    Naver Maps:{' '}
                    {status.bridgeStatus.naverMapsAvailable ? 'Detected' : 'Not detected'}
                  </dt>
                  <dd
                    className={`optihome-badge ${
                      status.bridgeStatus.naverMapsAvailable
                        ? 'optihome-badge-ok'
                        : 'optihome-badge-muted'
                    }`}
                  >
                    {status.bridgeStatus.naverMapsAvailable ? 'LIVE' : 'WAIT'}
                  </dd>
                </div>
                <div className="optihome-status-row">
                  <dt>
                    API Keys: {status.configuredKeyCount} / {status.totalKeyCount}
                  </dt>
                  <dd className="optihome-badge optihome-badge-muted">
                    {status.configuredKeyCount === status.totalKeyCount ? 'FULL' : 'PARTIAL'}
                  </dd>
                </div>
              </dl>
            )}
          </footer>
        </section>
      )}

      <button
        type="button"
        className="optihome-fab"
        aria-label={isOpen ? 'Close OptiHome Assistant' : 'Open OptiHome Assistant'}
        aria-expanded={isOpen}
        onClick={() => setIsOpen((prev) => !prev)}
      >
        <span className="optihome-fab-icon" aria-hidden="true">
          ⌂
        </span>
        <span className="optihome-fab-label">OptiHome</span>
      </button>
    </div>
  );
}
