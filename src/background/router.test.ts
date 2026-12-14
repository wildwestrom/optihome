import { describe, expect, it, vi } from 'vitest';
import { createInMemoryStorage } from '../shared/config/apiKeys';
import { createBackgroundRouter } from './router';

describe('background service worker router', () => {
  it('seeds dev API keys on initialize and reports configured key count on PING', async () => {
    const storage = createInMemoryStorage();
    const openOptionsPage = vi.fn().mockResolvedValue(undefined);
    const router = createBackgroundRouter({
      storage,
      devSeedKeys: {
        GEMINI_API_KEY: 'gem-dev',
        TRAVELTIME_APP_ID: 'tt-app',
      },
      openOptionsPage,
      now: () => 1700000000000,
    });

    await router.initialize();

    const response = await router.handleMessage({
      type: 'PING',
      bridgeStatus: { ok: true, naverMapsAvailable: true, href: 'https://fin.land.naver.com/map' },
    });

    expect(response).toEqual({
      ok: true,
      type: 'PONG',
      workerReady: true,
      configuredKeyCount: 2,
      totalKeyCount: 5,
      bridgeStatus: { ok: true, naverMapsAvailable: true, href: 'https://fin.land.naver.com/map' },
      timestamp: 1700000000000,
    });
  });

  it('opens the options page on OPEN_OPTIONS', async () => {
    const storage = createInMemoryStorage();
    const openOptionsPage = vi.fn().mockResolvedValue(undefined);
    const router = createBackgroundRouter({
      storage,
      devSeedKeys: {},
      openOptionsPage,
    });

    const response = await router.handleMessage({ type: 'OPEN_OPTIONS' });
    expect(openOptionsPage).toHaveBeenCalledTimes(1);
    expect(response).toEqual({ ok: true, type: 'OPTIONS_OPENED' });
  });

  it('returns an error response for unknown or malformed message payloads', async () => {
    const storage = createInMemoryStorage();
    const router = createBackgroundRouter({
      storage,
      devSeedKeys: {},
      openOptionsPage: vi.fn().mockResolvedValue(undefined),
    });

    expect((await router.handleMessage({ type: 'UNKNOWN' })).ok).toBe(false);
    expect((await router.handleMessage({ type: 'PING' })).ok).toBe(false);
    expect((await router.handleMessage({ type: 'PING', bridgeStatus: 'bad' })).ok).toBe(false);
  });
});
