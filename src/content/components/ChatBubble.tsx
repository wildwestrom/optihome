import { type FormEvent, useEffect, useRef, useState } from 'react';
import type { ChatHistoryEntry, ChatMessage } from '../../shared/chat/types';
import {
  type CriteriaPatch,
  type SearchCriteria,
  applyCriteriaPatch,
  createEmptySearchCriteria,
} from '../../shared/domain/criteria';
import { buildCriteriaChips } from '../../shared/domain/criteriaChips';
import { getCommuteColor } from '../../shared/geo/commutePalette';
import type { PongWorkerResponse } from '../../shared/messaging/protocol';
import type {
  ChatTurnExecutionResult,
  ChatTurnParams,
  CriteriaChangeResult,
} from '../coordinator';
import { useElementLeftEdge } from '../hooks/useElementLeftEdge';
import {
  INITIAL_WIZARD_STATE,
  WIZARD_INTRO_MESSAGE,
  type WizardQuickReply,
  type WizardState,
  getActiveWizardStep,
} from './chatWizard';

export interface ChatBubbleProps {
  readonly onSendMessage?: (params: ChatTurnParams) => Promise<ChatTurnExecutionResult>;
  readonly onApplyCriteriaPatch?: (
    patch: CriteriaPatch,
    currentCriteria: SearchCriteria,
  ) => Promise<CriteriaChangeResult>;
  readonly onSyncCriteriaFromUrl?: (existing?: SearchCriteria) => SearchCriteria;
  readonly onCheckConnection: () => Promise<PongWorkerResponse>;
  readonly onOpenSettings: () => Promise<void>;
  readonly onPanelLeftEdgeChange?: (panelLeftPx: number | null) => void;
}

export function ChatBubble({
  onSendMessage,
  onApplyCriteriaPatch,
  onSyncCriteriaFromUrl,
  onCheckConnection,
  onOpenSettings,
  onPanelLeftEdgeChange,
}: ChatBubbleProps) {
  const [isOpen, setIsOpen] = useState(false);
  const [criteria, setCriteria] = useState<SearchCriteria>(() =>
    onSyncCriteriaFromUrl ? onSyncCriteriaFromUrl() : createEmptySearchCriteria(),
  );
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [wizardState, setWizardState] = useState<WizardState>(INITIAL_WIZARD_STATE);
  const [input, setInput] = useState('');
  const [sending, setSending] = useState(false);
  const [updatingCriteria, setUpdatingCriteria] = useState(false);
  const [requiredIntersectionEmpty, setRequiredIntersectionEmpty] = useState(false);
  const [status, setStatus] = useState<PongWorkerResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);

  const messageCounterRef = useRef(0);
  const messagesEndRef = useRef<HTMLDivElement | null>(null);
  const panelRef = useRef<HTMLElement | null>(null);

  const nextMessageId = (): string => {
    messageCounterRef.current += 1;
    return `msg-${messageCounterRef.current}`;
  };

  useElementLeftEdge(panelRef, isOpen, onPanelLeftEdgeChange);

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
  const activeWizardStep = getActiveWizardStep(criteria, wizardState);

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

  const handleApplyPatch = async (
    patch: CriteriaPatch,
  ): Promise<SearchCriteria | null> => {
    if (isBusy) {
      return null;
    }
    setError(null);

    if (!onApplyCriteriaPatch) {
      const next = applyCriteriaPatch(patch, criteria);
      setCriteria(next);
      return next;
    }

    setUpdatingCriteria(true);
    try {
      const result = await onApplyCriteriaPatch(patch, criteria);
      applyCriteriaOutcome(result);
      return result.nextCriteria;
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      return null;
    } finally {
      setUpdatingCriteria(false);
    }
  };

  const handleWizardQuickReply = async (reply: WizardQuickReply) => {
    if (isBusy) {
      return;
    }
    let nextCriteria = criteria;
    if (reply.patch) {
      const applied = await handleApplyPatch(reply.patch);
      if (!applied) {
        return;
      }
      nextCriteria = applied;
    }

    const nextWizardState: WizardState =
      reply.skipStep || reply.completesWizard
        ? {
            skippedSteps:
              reply.skipStep && !wizardState.skippedSteps.includes(reply.skipStep)
                ? [...wizardState.skippedSteps, reply.skipStep]
                : wizardState.skippedSteps,
            completed: wizardState.completed || Boolean(reply.completesWizard),
          }
        : wizardState;

    if (nextWizardState !== wizardState) {
      setWizardState(nextWizardState);
    }

    const nextStep = getActiveWizardStep(nextCriteria, nextWizardState);
    const assistantFollowUp = reply.assistantNote ?? nextStep?.prompt;

    setMessages((prev) => {
      const next: ChatMessage[] = [
        ...prev,
        { id: nextMessageId(), role: 'user', content: reply.userEcho },
      ];
      if (assistantFollowUp) {
        next.push({
          id: nextMessageId(),
          role: 'assistant',
          content: assistantFollowUp,
        });
      }
      return next;
    });
  };

  return (
    <div className="optihome-widget">
      {isOpen && (
        <section
          ref={panelRef}
          className="optihome-panel"
          role="dialog"
          aria-label="OptiHome 도우미"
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
                설정
              </button>
              <button
                type="button"
                className="optihome-icon-btn"
                aria-label="OptiHome 접기"
                onClick={() => setIsOpen(false)}
              >
                ✕
              </button>
            </div>
          </header>

          <div className="optihome-controls">
            <div className="optihome-controls-row">
              <span className="optihome-controls-label">적용된 필터</span>
              <label className="optihome-toggle">
                <input
                  type="checkbox"
                  checked={criteria.hideTraps}
                  disabled={isBusy}
                  onChange={(e) => void handleApplyPatch({ hideTraps: e.target.checked })}
                />
                <span>함정 매물 숨기기</span>
              </label>
            </div>

            {chips.length > 0 ? (
              <ul className="optihome-chips" aria-label="적용된 검색 조건">
                {chips.map((chip) => {
                  const commuteColor =
                    chip.kind === 'commute' && chip.colorIndex !== undefined
                      ? getCommuteColor(chip.colorIndex)
                      : null;
                  const chipStyle = commuteColor
                    ? {
                        background: commuteColor.labelBg,
                        color: commuteColor.labelText,
                        border: `1px solid ${commuteColor.labelBorder}`,
                      }
                    : undefined;
                  return (
                    <li
                      key={chip.id}
                      className={`optihome-chip optihome-chip-${chip.kind}`}
                      style={chipStyle}
                    >
                      {commuteColor && (
                        <span
                          className="optihome-chip-dot"
                          style={{ background: commuteColor.stroke }}
                          aria-hidden="true"
                        />
                      )}
                      <span className="optihome-chip-label">{chip.label}</span>
                      <button
                        type="button"
                        className="optihome-chip-remove"
                        aria-label={`${chip.label} 제거`}
                        disabled={isBusy}
                        onClick={() => void handleApplyPatch(chip.removePatch)}
                      >
                        ×
                      </button>
                    </li>
                  );
                })}
              </ul>
            ) : (
              <p className="optihome-chips-empty">
                아직 적용된 필터가 없습니다. 예산, 면적, 통근 조건을 말해 주세요.
              </p>
            )}

            {requiredIntersectionEmpty && (
              <div className="optihome-notice" role="status">
                필수 통근 조건들의 교집합 영역이 없습니다. 통근 시간을 늘리거나 일부 조건을 선호로 변경해 보세요.
              </div>
            )}
          </div>

          <div className="optihome-messages" aria-live="polite">
            <div className="optihome-msg optihome-msg-assistant optihome-intro">
              {WIZARD_INTRO_MESSAGE}
            </div>
            {messages.map((msg) => (
              <div
                key={msg.id}
                className={`optihome-msg optihome-msg-${msg.role}`}
              >
                {msg.content}
              </div>
            ))}
            {activeWizardStep && !sending && (
              <div className="optihome-wizard-step" data-wizard-step={activeWizardStep.id}>
                {messages[messages.length - 1]?.content !== activeWizardStep.prompt && (
                  <div className="optihome-msg optihome-msg-assistant">
                    {activeWizardStep.prompt}
                  </div>
                )}
                <div
                  className="optihome-wizard-replies"
                  role="group"
                  aria-label="빠른 조건 선택"
                >
                  {activeWizardStep.quickReplies.map((reply) => (
                    <button
                      key={reply.id}
                      type="button"
                      className="optihome-wizard-chip"
                      disabled={isBusy}
                      onClick={() => void handleWizardQuickReply(reply)}
                    >
                      {reply.label}
                    </button>
                  ))}
                </div>
              </div>
            )}
            {sending && (
              <div className="optihome-msg optihome-msg-assistant optihome-msg-loading">
                필터와 지도를 업데이트하는 중…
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
                설정 열기
              </button>
            </div>
          )}

          <form className="optihome-composer" onSubmit={(e) => void handleSubmit(e)}>
            <input
              type="text"
              className="optihome-input"
              aria-label="OptiHome에게 질문하기"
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
              {sending ? '…' : '전송'}
            </button>
          </form>

          <footer className="optihome-footer">
            <button
              type="button"
              className="optihome-link-btn"
              disabled={checking}
              onClick={() => void handleCheck()}
            >
              {checking ? '확인 중…' : '연결 확인'}
            </button>

            {status && (
              <dl className="optihome-status-list">
                <div className="optihome-status-row">
                  <dt>백그라운드 워커: 준비됨</dt>
                  <dd className="optihome-badge optihome-badge-ok">정상</dd>
                </div>
                <div className="optihome-status-row">
                  <dt>
                    페이지 브리지: {status.bridgeStatus.ok ? '연결됨' : '연결 불가'}
                  </dt>
                  <dd
                    className={`optihome-badge ${
                      status.bridgeStatus.ok ? 'optihome-badge-ok' : 'optihome-badge-warn'
                    }`}
                  >
                    {status.bridgeStatus.ok ? '정상' : '오류'}
                  </dd>
                </div>
                <div className="optihome-status-row">
                  <dt>
                    네이버 지도:{' '}
                    {status.bridgeStatus.naverMapsAvailable ? '감지됨' : '미감지'}
                  </dt>
                  <dd
                    className={`optihome-badge ${
                      status.bridgeStatus.naverMapsAvailable
                        ? 'optihome-badge-ok'
                        : 'optihome-badge-muted'
                    }`}
                  >
                    {status.bridgeStatus.naverMapsAvailable ? '활성' : '대기'}
                  </dd>
                </div>
                <div className="optihome-status-row">
                  <dt>
                    API 키: {status.configuredKeyCount} / {status.totalKeyCount}
                  </dt>
                  <dd className="optihome-badge optihome-badge-muted">
                    {status.configuredKeyCount === status.totalKeyCount ? '완료' : '일부'}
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
        aria-label={isOpen ? 'OptiHome 도우미 닫기' : 'OptiHome 도우미 열기'}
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
