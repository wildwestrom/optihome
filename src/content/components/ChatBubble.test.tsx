import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { GEMINI_API_BASE_URL } from '../../background/clients/gemini';
import { NAVER_GEOCODE_URL } from '../../background/clients/naverGeocoder';
import { TRAVELTIME_TIME_MAP_URL } from '../../background/clients/travelTime';
import { createInMemoryStorage } from '../../shared/config/apiKeys';
import { createBridgeClient } from '../../shared/messaging/bridgeClient';
import { installMainWorldBridge } from '../../main-world/bridge';
import { createBackgroundRouter } from '../../background/router';
import { createContentCoordinator } from '../coordinator';
import { createNaverLandFilterController } from '../naverLand/filterController';
import type { ListingMonitor } from '../naverLand/listingMonitor';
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

  it('runs a full conversational turn, renders removable criteria chips, and toggles Hide traps', async () => {
    const user = userEvent.setup();
    let currentHref = 'https://fin.land.naver.com/map?center=37.5-127.0&realEstateTypes=A01';

    const fetchMock = vi.fn<typeof fetch>().mockImplementation(async (input) => {
      const url = String(input);
      if (url.startsWith(GEMINI_API_BASE_URL)) {
        return new Response(
          JSON.stringify({
            candidates: [
              {
                content: {
                  parts: [
                    {
                      text: JSON.stringify({
                        reply: '강남역 30분 이내 전세 4억 이하 조건을 적용했습니다.',
                        patch: {
                          deals: { kind: 'set', value: ['jeonse'] },
                          budget: { maxDeposit: { kind: 'set', value: 40000 } },
                          minFloorSpace: { kind: 'set', value: 59 },
                          commutes: {
                            upserts: [
                              {
                                label: '강남역',
                                maxTravelMinutes: 30,
                                priority: 'required',
                                transportMode: 'publicTransit',
                              },
                            ],
                          },
                        },
                      }),
                    },
                  ],
                },
              },
            ],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      if (url.startsWith(NAVER_GEOCODE_URL)) {
        return new Response(
          JSON.stringify({
            status: 'OK',
            addresses: [{ x: '127.0276', y: '37.4979', roadAddress: '서울 강남구' }],
          }),
          { status: 200 },
        );
      }
      if (url === TRAVELTIME_TIME_MAP_URL) {
        return new Response(
          JSON.stringify({
            type: 'FeatureCollection',
            features: [
              {
                type: 'Feature',
                properties: {},
                geometry: {
                  type: 'Polygon',
                  coordinates: [
                    [
                      [127.0, 37.48],
                      [127.06, 37.48],
                      [127.06, 37.52],
                      [127.0, 37.52],
                      [127.0, 37.48],
                    ],
                  ],
                },
              },
            ],
          }),
          { status: 200 },
        );
      }
      throw new Error(`Unexpected URL: ${url}`);
    });

    const storage = createInMemoryStorage();
    const router = createBackgroundRouter({
      storage,
      devSeedKeys: {
        GEMINI_API_KEY: 'gem-1',
        'X-NCP-APIGW-API-KEY-ID': 'ncp-id',
        'X-NCP-APIGW-API-KEY': 'ncp-secret',
        TRAVELTIME_APP_ID: 'tt-app',
        TRAVELTIME_API_KEY: 'tt-key',
      },
      openOptionsPage: vi.fn().mockResolvedValue(undefined),
      fetchFn: fetchMock,
    });
    await router.initialize();

    const bridgeClient = {
      ping: vi.fn().mockResolvedValue({ ok: true, naverMapsAvailable: true }),
      renderIsochrones: vi.fn().mockResolvedValue({ ok: true, mapFound: true, renderedPolygonCount: 1 }),
      clearIsochrones: vi.fn().mockResolvedValue({ ok: true, mapFound: true, renderedPolygonCount: 0 }),
      navigateFilterUrl: vi.fn(async (url: string) => {
        currentHref = url;
        return { ok: true, strategy: 'next-router' as const, href: url };
      }),
      syncInterceptedListings: vi.fn().mockResolvedValue([]),
      onListingBatch: vi.fn().mockReturnValue(() => undefined),
    };

    const listingMonitor: ListingMonitor = {
      start: vi.fn(),
      stop: vi.fn(),
      ingestRecords: vi.fn(),
      setCommuteOverlay: vi.fn(),
      setHideTraps: vi.fn(),
      refresh: vi.fn(),
      getEvaluations: vi.fn().mockReturnValue(new Map()),
    };

    const coordinator = createContentCoordinator({
      bridgeClient,
      sendToBackground: (msg) => router.handleMessage(msg),
      filterController: createNaverLandFilterController({
        getHref: () => currentHref,
        doc: document,
        bridgeClient,
      }),
      listingMonitor,
    });

    render(
      <ChatBubble
        onSendMessage={(params) => coordinator.runChatTurn(params)}
        onApplyCriteriaPatch={(patch, criteria) => coordinator.applyCriteriaChange(patch, criteria)}
        onSyncCriteriaFromUrl={(existing) => coordinator.syncCriteriaFromUrl(existing)}
        onCheckConnection={() => coordinator.checkConnection()}
        onOpenSettings={() => coordinator.openSettings()}
      />,
    );

    await user.click(screen.getByRole('button', { name: /open optihome assistant/i }));

    // Initial URL sync should already show Apartment chip
    expect(screen.getByText('Apartment')).toBeInTheDocument();

    const input = screen.getByRole('textbox', { name: /ask optihome/i });
    await user.type(input, '강남역 30분 전세 4억 이하 59제곱 이상');
    await user.click(screen.getByRole('button', { name: /^send$/i }));

    await waitFor(() => {
      expect(screen.getByText('강남역 30분 이내 전세 4억 이하 조건을 적용했습니다.')).toBeInTheDocument();
    });

    // Active criteria chips rendered
    expect(screen.getByText('Apartment')).toBeInTheDocument();
    expect(screen.getByText('Jeonse')).toBeInTheDocument();
    expect(screen.getByText('Deposit ≤ 4억')).toBeInTheDocument();
    expect(screen.getByText('Area ≥ 59㎡')).toBeInTheDocument();
    expect(screen.getByText('강남역 ≤30m (Required)')).toBeInTheDocument();
    expect(bridgeClient.renderIsochrones).toHaveBeenCalledTimes(1);

    // One-click chip removal removes the commute chip and clears overlays
    await user.click(screen.getByRole('button', { name: /remove 강남역/i }));
    await waitFor(() => {
      expect(screen.queryByText('강남역 ≤30m (Required)')).not.toBeInTheDocument();
    });
    expect(bridgeClient.clearIsochrones).toHaveBeenCalledTimes(1);

    // Hide traps quick toggle updates listingMonitor
    const hideTrapsCheckbox = screen.getByRole('checkbox', { name: /hide traps/i });
    expect(hideTrapsCheckbox).not.toBeChecked();
    await user.click(hideTrapsCheckbox);
    await waitFor(() => {
      expect(hideTrapsCheckbox).toBeChecked();
    });
    expect(listingMonitor.setHideTraps).toHaveBeenLastCalledWith(true);
  });

  it('surfaces missing API key errors inline with a working Open Settings button', async () => {
    const user = userEvent.setup();
    const storage = createInMemoryStorage();
    const openOptionsPage = vi.fn().mockResolvedValue(undefined);
    const router = createBackgroundRouter({
      storage,
      devSeedKeys: {},
      openOptionsPage,
    });
    await router.initialize();

    const bridgeClient = createBridgeClient(window, { timeoutMs: 200 });
    const coordinator = createContentCoordinator({
      bridgeClient,
      sendToBackground: (msg) => router.handleMessage(msg),
      filterController: createNaverLandFilterController({
        getHref: () => 'https://fin.land.naver.com/map',
        doc: document,
        bridgeClient,
      }),
    });

    render(
      <ChatBubble
        onSendMessage={(params) => coordinator.runChatTurn(params)}
        onApplyCriteriaPatch={(patch, criteria) => coordinator.applyCriteriaChange(patch, criteria)}
        onSyncCriteriaFromUrl={(existing) => coordinator.syncCriteriaFromUrl(existing)}
        onCheckConnection={() => coordinator.checkConnection()}
        onOpenSettings={() => coordinator.openSettings()}
      />,
    );

    await user.click(screen.getByRole('button', { name: /open optihome assistant/i }));
    await user.type(screen.getByRole('textbox', { name: /ask optihome/i }), '강남역 30분');
    await user.click(screen.getByRole('button', { name: /^send$/i }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent(/GEMINI_API_KEY/i);

    // Failed user turn is rolled back from history and restored into the input box
    expect(screen.getByRole('textbox', { name: /ask optihome/i })).toHaveValue('강남역 30분');
    expect(screen.queryByText('강남역 30분')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /open settings/i }));
    expect(openOptionsPage).toHaveBeenCalledTimes(1);
  });
});
