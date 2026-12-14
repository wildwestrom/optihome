import { useState } from 'react';
import type { PongWorkerResponse } from '../../shared/messaging/protocol';

export interface ChatBubbleProps {
  readonly onCheckConnection: () => Promise<PongWorkerResponse>;
  readonly onOpenSettings: () => Promise<void>;
}

export function ChatBubble({ onCheckConnection, onOpenSettings }: ChatBubbleProps) {
  const [isOpen, setIsOpen] = useState(false);
  const [status, setStatus] = useState<PongWorkerResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);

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

          <div className="optihome-body">
            <p className="optihome-intro">
              OptiHome MV3 extension is active on Naver Land. Use the check below to
              verify end-to-end messaging across the Shadow DOM UI, content script,
              MAIN-world bridge, and background worker.
            </p>

            <button
              type="button"
              className="optihome-primary-btn"
              disabled={checking}
              onClick={() => void handleCheck()}
            >
              {checking ? 'Checking…' : 'Verify Connection'}
            </button>

            {error && (
              <div className="optihome-error" role="alert">
                {error}
              </div>
            )}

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
          </div>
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
