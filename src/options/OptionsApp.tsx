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
  user: 'Overridden',
  'dev-seed': 'Dev .env',
  unset: 'Not set',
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
      setStatusMessage('Saved to chrome.storage.local.');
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
      setStatusMessage(`Reset ${key} to dev default.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <main className="options-shell">
      <header className="options-header">
        <h1>OptiHome Settings</h1>
        <p>
          Manage API keys stored in <code>chrome.storage.local</code>. Development builds
          pre-seed missing keys from <code>.env</code>; any edits saved here override
          them at runtime.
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
                  placeholder={`Enter ${entry.name}`}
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
                  {isVisible ? 'Hide' : 'Show'}
                </button>
                {entry.isOverridden && entry.hasDevDefault && (
                  <button
                    type="button"
                    className="options-secondary-btn"
                    aria-label={`Reset ${entry.name} to dev default`}
                    onClick={() => void handleReset(entry.name)}
                  >
                    Reset
                  </button>
                )}
              </div>
            </div>
          );
        })}

        <div className="options-actions">
          <button type="submit" className="options-primary-btn" disabled={saving}>
            {saving ? 'Saving…' : 'Save Changes'}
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
