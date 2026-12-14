import apiKeyConfig from './apiKeyConfig.json';

export type ApiKeyName = keyof typeof apiKeyConfig;

export const API_KEY_NAMES = Object.keys(apiKeyConfig) as readonly ApiKeyName[];

export type ApiKeys = Partial<Record<ApiKeyName, string>>;

export type ApiKeySource = 'user' | 'dev-seed' | 'unset';

export interface ApiKeyMetadata {
  readonly name: ApiKeyName;
  readonly label: string;
  readonly description: string;
}

export const API_KEY_METADATA: readonly ApiKeyMetadata[] = API_KEY_NAMES.map((name) => ({
  name,
  label: apiKeyConfig[name].label,
  description: apiKeyConfig[name].description,
}));

export interface ApiKeyEntry {
  readonly name: ApiKeyName;
  readonly label: string;
  readonly description: string;
  readonly value: string;
  readonly source: ApiKeySource;
  readonly isOverridden: boolean;
  readonly hasDevDefault: boolean;
}

export interface StorageAreaLike {
  get(keys: string | string[]): Promise<Record<string, unknown>>;
  set(items: Record<string, unknown>): Promise<void>;
}

const STORAGE_KEY = 'optihome.apiKeys.v1';

interface PersistedApiKeyState {
  values: Partial<Record<ApiKeyName, string>>;
  userOverridden: Partial<Record<ApiKeyName, boolean>>;
}

function emptyState(): PersistedApiKeyState {
  return { values: {}, userOverridden: {} };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

async function readState(storage: StorageAreaLike): Promise<PersistedApiKeyState> {
  const raw = await storage.get(STORAGE_KEY);
  const stored = raw[STORAGE_KEY];
  if (!isRecord(stored)) {
    return emptyState();
  }
  const values: Partial<Record<ApiKeyName, string>> = {};
  const userOverridden: Partial<Record<ApiKeyName, boolean>> = {};

  if (isRecord(stored.values)) {
    for (const key of API_KEY_NAMES) {
      const candidate = stored.values[key];
      if (typeof candidate === 'string') {
        values[key] = candidate;
      }
    }
  }
  if (isRecord(stored.userOverridden)) {
    for (const key of API_KEY_NAMES) {
      if (stored.userOverridden[key] === true) {
        userOverridden[key] = true;
      }
    }
  }
  return { values, userOverridden };
}

async function writeState(storage: StorageAreaLike, state: PersistedApiKeyState): Promise<void> {
  await storage.set({ [STORAGE_KEY]: state });
}

export function getBuildDevSeedKeys(): ApiKeys {
  if (typeof __OPTIHOME_DEV_SEED_KEYS__ === 'undefined') {
    return {};
  }
  return __OPTIHOME_DEV_SEED_KEYS__;
}

/**
 * Pre-seed any missing (and not user-overridden) API keys from dev build defaults
 * into chrome.storage.local. Never overwrites explicit user overrides.
 */
export async function seedApiKeysIfMissing(
  storage: StorageAreaLike,
  devSeedKeys: ApiKeys = getBuildDevSeedKeys(),
): Promise<boolean> {
  const state = await readState(storage);
  let changed = false;

  for (const key of API_KEY_NAMES) {
    if (state.userOverridden[key]) {
      continue;
    }
    const existing = state.values[key];
    const seedValue = devSeedKeys[key]?.trim();
    if ((!existing || existing.trim().length === 0) && seedValue) {
      state.values[key] = seedValue;
      changed = true;
    }
  }

  if (changed) {
    await writeState(storage, state);
  }
  return changed;
}

export async function saveApiKeyOverrides(
  storage: StorageAreaLike,
  updates: Partial<Record<ApiKeyName, string>>,
): Promise<void> {
  const state = await readState(storage);
  for (const key of API_KEY_NAMES) {
    if (!(key in updates)) {
      continue;
    }
    const trimmed = (updates[key] ?? '').trim();
    state.values[key] = trimmed;
    state.userOverridden[key] = true;
  }
  await writeState(storage, state);
}

export async function resetApiKeyToDefault(
  storage: StorageAreaLike,
  key: ApiKeyName,
  devSeedKeys: ApiKeys = getBuildDevSeedKeys(),
): Promise<void> {
  const state = await readState(storage);
  delete state.userOverridden[key];
  const seedValue = devSeedKeys[key]?.trim();
  if (seedValue) {
    state.values[key] = seedValue;
  } else {
    delete state.values[key];
  }
  await writeState(storage, state);
}

export async function getEffectiveApiKeys(storage: StorageAreaLike): Promise<ApiKeys> {
  const state = await readState(storage);
  const result: ApiKeys = {};
  for (const key of API_KEY_NAMES) {
    const val = state.values[key]?.trim();
    if (val) {
      result[key] = val;
    }
  }
  return result;
}

export async function loadApiKeyEntries(
  storage: StorageAreaLike,
  devSeedKeys: ApiKeys = getBuildDevSeedKeys(),
): Promise<ApiKeyEntry[]> {
  const state = await readState(storage);
  return API_KEY_METADATA.map((meta) => {
    const value = state.values[meta.name]?.trim() ?? '';
    const isOverridden = state.userOverridden[meta.name] === true;
    const hasDevDefault = Boolean(devSeedKeys[meta.name]?.trim());

    let source: ApiKeySource = 'unset';
    if (isOverridden && value.length > 0) {
      source = 'user';
    } else if (!isOverridden && value.length > 0) {
      source = 'dev-seed';
    }

    return {
      ...meta,
      value,
      source,
      isOverridden,
      hasDevDefault,
    };
  });
}

export function createInMemoryStorage(): StorageAreaLike {
  const store = new Map<string, unknown>();
  return {
    async get(keys) {
      const list = Array.isArray(keys) ? keys : [keys];
      const out: Record<string, unknown> = {};
      for (const k of list) {
        if (store.has(k)) {
          out[k] = structuredClone(store.get(k));
        }
      }
      return out;
    },
    async set(items) {
      for (const [k, v] of Object.entries(items)) {
        store.set(k, structuredClone(v));
      }
    },
  };
}
