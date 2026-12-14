import { type FormEvent, useCallback, useEffect, useState } from 'react';
import {
  type ApiKeyEntry,
  type ApiKeyName,
  type ApiKeys,
  type StorageAreaLike,
  loadApiKeyEntries,
  resetApiKeyToDefault,
  saveApiKeyOverrides,
  seedApiKeysIfMissing,
} from '../shared/config/apiKeys';

export interface OptionsAppProps {
  readonly storage: StorageAreaLike;
  readonly devSeedKeys: ApiKeys;
}

const SOURCE_LABELS: Record<ApiKeyEntry['source'], string> = {
  user: '사용자 지정',
  'dev-seed': '개발 .env',
  unset: '미설정',
};

export function OptionsApp({ storage, devSeedKeys }: OptionsAppProps) {
  const [entries, setEntries] = useState<ApiKeyEntry[]>([]);
  const [drafts, setDrafts] = useState<Partial<Record<ApiKeyName, string>>>({});
  const [revealed, setRevealed] = useState<Partial<Record<ApiKeyName, boolean>>>({});
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const refresh = useCallback(async () => {
    await seedApiKeysIfMissing(storage, devSeedKeys);
    const loaded = await loadApiKeyEntries(storage, devSeedKeys);
    setEntries(loaded);
    const nextDrafts: Partial<Record<ApiKeyName, string>> = {};
    for (const entry of loaded) {
      nextDrafts[entry.name] = entry.value;
    }
    setDrafts(nextDrafts);
  }, [storage, devSeedKeys]);

  useEffect(() => {
    void refresh().catch((err: unknown) => {
      setError(err instanceof Error ? err.message : String(err));
    });
  }, [refresh]);

  const handleSave = async (event: FormEvent) => {
    event.preventDefault();
    setSaving(true);
    setError(null);
    setStatusMessage(null);

    try {
      const updates: Partial<Record<ApiKeyName, string>> = {};
      for (const entry of entries) {
        const draftValue = (drafts[entry.name] ?? '').trim();
        if (draftValue !== entry.value) {
          updates[entry.name] = draftValue;
        }
      }
      if (Object.keys(updates).length > 0) {
        await saveApiKeyOverrides(storage, updates);
      }
      await refresh();
      setStatusMessage('브라우저 저장소(chrome.storage.local)에 저장되었습니다.');
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  const handleReset = async (key: ApiKeyName) => {
    setError(null);
    setStatusMessage(null);
    try {
      await resetApiKeyToDefault(storage, key, devSeedKeys);
      await refresh();
      setStatusMessage(`${key} 값을 개발 기본값으로 초기화했습니다.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <main className="options-shell">
      <header className="options-header">
        <h1>OptiHome 설정</h1>
        <p>
          <code>chrome.storage.local</code>에 저장되는 API 키를 관리합니다. 개발 빌드에서는{' '}
          <code>.env</code>의 키가 기본값으로 채워지며, 여기에서 저장한 값이 실행 시 우선 적용됩니다.
        </p>
      </header>

      <form className="options-form" onSubmit={(e) => void handleSave(e)}>
        {entries.map((entry) => {
          const inputId = `key-${entry.name}`;
          const isVisible = revealed[entry.name] === true;
          return (
            <div key={entry.name} className="options-field">
              <div className="options-field-top">
                <label htmlFor={inputId} className="options-label">
                  <span className="options-label-title">{entry.label}</span>
                  <code className="options-key-name">{entry.name}</code>
                </label>
                <span className={`options-source options-source-${entry.source}`}>
                  {SOURCE_LABELS[entry.source]}
                </span>
              </div>

              <p className="options-description">{entry.description}</p>

              <div className="options-input-row">
                <input
                  id={inputId}
                  type={isVisible ? 'text' : 'password'}
                  className="options-input"
                  value={drafts[entry.name] ?? ''}
                  autoComplete="off"
                  spellCheck={false}
                  placeholder={`${entry.name} 입력`}
                  onChange={(e) =>
                    setDrafts((prev) => ({ ...prev, [entry.name]: e.target.value }))
                  }
                />
                <button
                  type="button"
                  className="options-secondary-btn"
                  onClick={() =>
                    setRevealed((prev) => ({ ...prev, [entry.name]: !isVisible }))
                  }
                >
                  {isVisible ? '숨기기' : '보기'}
                </button>
                {entry.isOverridden && entry.hasDevDefault && (
                  <button
                    type="button"
                    className="options-secondary-btn"
                    aria-label={`${entry.name} 기본값으로 초기화`}
                    onClick={() => void handleReset(entry.name)}
                  >
                    초기화
                  </button>
                )}
              </div>
            </div>
          );
        })}

        <div className="options-actions">
          <button type="submit" className="options-primary-btn" disabled={saving}>
            {saving ? '저장 중…' : '변경사항 저장'}
          </button>
          {statusMessage && (
            <span className="options-status" role="status">
              {statusMessage}
            </span>
          )}
          {error && (
            <span className="options-error" role="alert">
              {error}
            </span>
          )}
        </div>
      </form>
    </main>
  );
}
