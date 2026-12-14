import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createInMemoryStorage } from '../../shared/config/apiKeys';
import { createBridgeClient } from '../../shared/messaging/bridgeClient';
import { installMainWorldBridge } from '../../main-world/bridge';
import { createBackgroundRouter } from '../../background/router';
import { createContentCoordinator } from '../coordinator';
import { createNaverLandFilterController } from '../naverLand/filterController';
import { ChatBubble } from './ChatBubble';

describe('ChatBubble & 4-layer round-trip messaging', () => {
  let cleanupBridge: (() => void) | undefined;

  afterEach(() => {
    cleanupBridge?.();
    cleanupBridge = undefined;
    delete (window as unknown as Record<string, unknown>).naver;
  });

  it('starts collapsed and toggles the chat panel open and closed', async () => {
    const user = userEvent.setup();
    const onCheckConnection = vi.fn().mockResolvedValue({
      ok: true,
      type: 'PONG',
      workerReady: true,
      configuredKeyCount: 5,
      totalKeyCount: 5,
      bridgeStatus: { ok: true, naverMapsAvailable: true },
      timestamp: 1,
    });
    const onOpenSettings = vi.fn().mockResolvedValue(undefined);

    render(
      <ChatBubble
        onCheckConnection={onCheckConnection}
        onOpenSettings={onOpenSettings}
      />,
    );

    const toggleButton = screen.getByRole('button', { name: /open optihome assistant/i });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();

    await user.click(toggleButton);
    expect(screen.getByRole('dialog', { name: /optihome assistant/i })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /collapse optihome/i }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('completes an end-to-end round-trip across UI -> content coordinator -> MAIN-world bridge -> background worker', async () => {
    const user = userEvent.setup();
    (window as unknown as Record<string, unknown>).naver = { maps: {} };
    cleanupBridge = installMainWorldBridge(window);

    const storage = createInMemoryStorage();
    const openOptionsPage = vi.fn().mockResolvedValue(undefined);
    const router = createBackgroundRouter({
      storage,
      devSeedKeys: {
        GEMINI_API_KEY: 'gem-1',
        TRAVELTIME_APP_ID: 'tt-app',
        TRAVELTIME_API_KEY: 'tt-key',
      },
      openOptionsPage,
    });
    await router.initialize();

    const bridgeClient = createBridgeClient(window, { timeoutMs: 200 });
    const coordinator = createContentCoordinator({
      bridgeClient,
      sendToBackground: (msg) => router.handleMessage(msg),
      filterController: createNaverLandFilterController({
        getHref: () => window.location.href,
        doc: document,
        bridgeClient,
      }),
    });

    render(
      <ChatBubble
        onCheckConnection={() => coordinator.checkConnection()}
        onOpenSettings={() => coordinator.openSettings()}
      />,
    );

    await user.click(screen.getByRole('button', { name: /open optihome assistant/i }));
    await user.click(screen.getByRole('button', { name: /verify connection/i }));

    await waitFor(() => {
      expect(screen.getByText(/Worker: Ready/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/MAIN Bridge: Connected/i)).toBeInTheDocument();
    expect(screen.getByText(/Naver Maps: Detected/i)).toBeInTheDocument();
    expect(screen.getByText(/API Keys: 3 \/ 5/i)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /settings/i }));
    expect(openOptionsPage).toHaveBeenCalledTimes(1);
  });
});
