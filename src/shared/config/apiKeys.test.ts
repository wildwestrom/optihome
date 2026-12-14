import { describe, expect, it } from 'vitest';
import {
  API_KEY_NAMES,
  createInMemoryStorage,
  getEffectiveApiKeys,
  loadApiKeyEntries,
  resetApiKeyToDefault,
  saveApiKeyOverrides,
  seedApiKeysIfMissing,
} from './apiKeys';

describe('apiKeys storage & dev pre-seeding', () => {
  it('defines the exact eight required API keys', () => {
    expect(API_KEY_NAMES).toEqual([
      'ANTHROPIC_API_KEY',
      'GEMINI_API_KEY',
      'TRAVELTIME_APP_ID',
      'TRAVELTIME_API_KEY',
      'X-NCP-APIGW-API-KEY-ID',
      'X-NCP-APIGW-API-KEY',
      'LIQUID_API_KEY',
      'TYPESAFE_API_KEY',
    ]);
  });

  it('pre-seeds missing keys from dev defaults into storage without overwriting user overrides', async () => {
    const storage = createInMemoryStorage();
    const devSeed = {
      GEMINI_API_KEY: 'dev-gemini',
      TRAVELTIME_APP_ID: 'dev-tt-app',
      'X-NCP-APIGW-API-KEY-ID': 'dev-naver-id',
    };

    await seedApiKeysIfMissing(storage, devSeed);
    expect(await getEffectiveApiKeys(storage)).toEqual({
      GEMINI_API_KEY: 'dev-gemini',
      TRAVELTIME_APP_ID: 'dev-tt-app',
      'X-NCP-APIGW-API-KEY-ID': 'dev-naver-id',
    });

    await saveApiKeyOverrides(storage, { GEMINI_API_KEY: 'user-gemini' });
    await seedApiKeysIfMissing(storage, {
      GEMINI_API_KEY: 'dev-gemini-updated',
      TRAVELTIME_API_KEY: 'dev-tt-key',
    });

    const entries = await loadApiKeyEntries(storage, devSeed);
    const byName = Object.fromEntries(entries.map((e) => [e.name, e]));
    expect(byName.GEMINI_API_KEY).toMatchObject({
      value: 'user-gemini',
      source: 'user',
      isOverridden: true,
    });
    expect(byName.TRAVELTIME_APP_ID).toMatchObject({
      value: 'dev-tt-app',
      source: 'dev-seed',
      isOverridden: false,
    });
    expect(byName.TRAVELTIME_API_KEY).toMatchObject({
      value: 'dev-tt-key',
      source: 'dev-seed',
      isOverridden: false,
    });
    expect(byName['X-NCP-APIGW-API-KEY']).toMatchObject({
      value: '',
      source: 'unset',
      isOverridden: false,
    });
  });

  it('marks cleared dev-seeded keys as overridden and restores them on reset', async () => {
    const storage = createInMemoryStorage();
    const devSeed = { GEMINI_API_KEY: 'dev-gemini' };

    await seedApiKeysIfMissing(storage, devSeed);
    await saveApiKeyOverrides(storage, { GEMINI_API_KEY: '' });

    // Re-seeding must respect that the user explicitly cleared it
    await seedApiKeysIfMissing(storage, devSeed);
    expect((await getEffectiveApiKeys(storage)).GEMINI_API_KEY).toBeUndefined();

    const entries = await loadApiKeyEntries(storage, devSeed);
    const geminiEntry = entries.find((e) => e.name === 'GEMINI_API_KEY');
    expect(geminiEntry).toMatchObject({
      value: '',
      source: 'unset',
      isOverridden: true,
      hasDevDefault: true,
    });

    // Resetting restores the dev seed value
    await resetApiKeyToDefault(storage, 'GEMINI_API_KEY', devSeed);
    expect((await getEffectiveApiKeys(storage)).GEMINI_API_KEY).toBe('dev-gemini');
  });
});
