import { afterEach, describe, expect, it } from 'vitest';
import { createBridgeClient } from './bridgeClient';
import { installMainWorldBridge } from '../../main-world/bridge';

describe('content <-> MAIN-world bridge messaging', () => {
  let cleanup: (() => void) | undefined;

  afterEach(() => {
    cleanup?.();
    cleanup = undefined;
    delete (window as unknown as Record<string, unknown>).naver;
  });

  it('completes a BRIDGE_PING -> BRIDGE_PONG round-trip and detects naver.maps availability', async () => {
    (window as unknown as Record<string, unknown>).naver = { maps: {} };
    cleanup = installMainWorldBridge(window);
    const client = createBridgeClient(window, { timeoutMs: 200 });

    const result = await client.ping();
    expect(result.ok).toBe(true);
    expect(result.naverMapsAvailable).toBe(true);
    expect(result.href).toBe(window.location.href);
  });

  it('reports naverMapsAvailable=false when window.naver.maps is absent', async () => {
    cleanup = installMainWorldBridge(window);
    const client = createBridgeClient(window, { timeoutMs: 200 });

    const result = await client.ping();
    expect(result.ok).toBe(true);
    expect(result.naverMapsAvailable).toBe(false);
  });

  it('ignores unrelated postMessage traffic and times out cleanly when bridge is absent', async () => {
    const client = createBridgeClient(window, { timeoutMs: 40 });

    window.postMessage({ channel: 'unrelated', type: 'NOISE' }, '*');
    const result = await client.ping();

    expect(result.ok).toBe(false);
    expect(result.naverMapsAvailable).toBe(false);
    expect(result.error).toMatch(/timed out/i);
  });
});
