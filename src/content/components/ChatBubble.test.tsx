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

    const toggleButton = screen.getByRole('button', { name: /OptiHome 도우미 열기/i });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();

    await user.click(toggleButton);
    expect(screen.getByRole('dialog', { name: /OptiHome 도우미/i })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /OptiHome 접기/i }));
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

    await user.click(screen.getByRole('button', { name: /OptiHome 도우미 열기/i }));
    await user.click(screen.getByRole('button', { name: /연결 확인/i }));

    await waitFor(() => {
      expect(screen.getByText(/백그라운드 워커: 준비됨/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/페이지 브리지: 연결됨/i)).toBeInTheDocument();
    expect(screen.getByText(/네이버 지도: 감지됨/i)).toBeInTheDocument();
    expect(screen.getByText(/API 키: 3 \/ 8/i)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^설정$/i }));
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
      setChatPanelLeftEdge: vi.fn().mockResolvedValue({ mapFound: true, refreshed: false }),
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

    await user.click(screen.getByRole('button', { name: /OptiHome 도우미 열기/i }));

    // Initial URL sync should already show 아파트 chip
    expect(screen.getByText('아파트')).toBeInTheDocument();

    const input = screen.getByRole('textbox', { name: /OptiHome에게 질문하기/i });
    await user.type(input, '강남역 30분 전세 4억 이하 59제곱 이상');
    await user.click(screen.getByRole('button', { name: /^전송$/i }));

    await waitFor(() => {
      expect(screen.getByText('강남역 30분 이내 전세 4억 이하 조건을 적용했습니다.')).toBeInTheDocument();
    });

    // Active criteria chips rendered
    expect(screen.getByText('아파트')).toBeInTheDocument();
    expect(screen.getByText('전세')).toBeInTheDocument();
    expect(screen.getByText('보증금 ≤ 4억')).toBeInTheDocument();
    expect(screen.getByText('전용면적 ≥ 59㎡')).toBeInTheDocument();
    expect(screen.getByText('강남역 30분 이내 (필수)')).toBeInTheDocument();
    expect(bridgeClient.renderIsochrones).toHaveBeenCalledTimes(1);

    // One-click chip removal removes the commute chip and clears overlays
    await user.click(screen.getByRole('button', { name: /강남역.*제거/i }));
    await waitFor(() => {
      expect(screen.queryByText('강남역 30분 이내 (필수)')).not.toBeInTheDocument();
    });
    expect(bridgeClient.clearIsochrones).toHaveBeenCalledTimes(1);

    // Hide traps quick toggle updates listingMonitor
    const hideTrapsCheckbox = screen.getByRole('checkbox', { name: /함정 매물 숨기기/i });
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

    await user.click(screen.getByRole('button', { name: /OptiHome 도우미 열기/i }));
    await user.type(screen.getByRole('textbox', { name: /OptiHome에게 질문하기/i }), '강남역 30분');
    await user.click(screen.getByRole('button', { name: /^전송$/i }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent(/GEMINI_API_KEY/i);

    // Failed user turn is rolled back from history and restored into the input box
    expect(screen.getByRole('textbox', { name: /OptiHome에게 질문하기/i })).toHaveValue('강남역 30분');
    expect(screen.queryByText('강남역 30분')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /설정 열기/i }));
    expect(openOptionsPage).toHaveBeenCalledTimes(1);
  });

  it('reports panel left coordinate when opened and null when closed via onPanelLeftEdgeChange', async () => {
    const user = userEvent.setup();
    const onPanelLeftEdgeChange = vi.fn();
    const rectSpy = vi
      .spyOn(HTMLElement.prototype, 'getBoundingClientRect')
      .mockReturnValue({
        left: 704,
        right: 1084,
        top: 365,
        bottom: 817,
        width: 380,
        height: 452,
        x: 704,
        y: 365,
        toJSON: () => ({}),
      } as DOMRect);

    try {
      render(
        <ChatBubble
          onCheckConnection={vi.fn()}
          onOpenSettings={vi.fn()}
          onPanelLeftEdgeChange={onPanelLeftEdgeChange}
        />,
      );

      await user.click(screen.getByRole('button', { name: /OptiHome 도우미 열기/i }));
      await waitFor(() => {
        expect(onPanelLeftEdgeChange).toHaveBeenLastCalledWith(704);
      });

      await user.click(screen.getByRole('button', { name: /OptiHome 접기/i }));
      await waitFor(() => {
        expect(onPanelLeftEdgeChange).toHaveBeenLastCalledWith(null);
      });
    } finally {
      rectSpy.mockRestore();
    }
  });

  it('guides the user through quick-reply wizard intake without calling the LLM and enables hideTraps on wrap-up', async () => {
    const user = userEvent.setup();
    const onSendMessage = vi.fn();

    render(
      <ChatBubble
        onSendMessage={onSendMessage}
        onCheckConnection={vi.fn()}
        onOpenSettings={vi.fn()}
      />,
    );

    await user.click(screen.getByRole('button', { name: /OptiHome 도우미 열기/i }));
    expect(screen.getByText(/30년 넘게 현장에서 집을 봐온 은퇴 공인중개사/)).toBeInTheDocument();

    // 1. Deal
    await user.click(screen.getByRole('button', { name: '전세로 볼래요' }));
    expect(screen.getByText('전세')).toBeInTheDocument();

    // 2. Budget
    await user.click(screen.getByRole('button', { name: '보증금 3억 이하' }));
    expect(screen.getByText('보증금 ≤ 3억')).toBeInTheDocument();

    // 3. Commute (skip)
    await user.click(screen.getByRole('button', { name: '통근 조건 없이 볼게요' }));

    // 4. Housing type
    await user.click(screen.getByRole('button', { name: '아파트 중심' }));
    expect(screen.getByText('아파트')).toBeInTheDocument();

    // 5. Wrap-up enables hideTraps by default
    const hideTrapsCheckbox = screen.getByRole('checkbox', { name: /함정 매물 숨기기/i });
    expect(hideTrapsCheckbox).not.toBeChecked();

    await user.click(
      screen.getByRole('button', { name: '좋아요, 함정 매물 가리고 시작할게요' }),
    );
    expect(hideTrapsCheckbox).toBeChecked();
    expect(screen.queryByRole('group', { name: '빠른 조건 선택' })).not.toBeInTheDocument();
    expect(onSendMessage).not.toHaveBeenCalled();

    // Follow-up free-text turn receives strictly alternating user/assistant history
    onSendMessage.mockResolvedValueOnce({
      reply: '지금 화면에 수상한 매물은 보이지 않아요.',
      patch: {},
      syncedCriteria: {
        housingTypes: ['apartment'],
        deals: ['jeonse'],
        budget: { maxSale: null, maxDeposit: 30000, maxMonthlyRent: null },
        minFloorSpace: null,
        maxFloorSpace: null,
        commutes: [],
        hideTraps: true,
      },
      nextCriteria: {
        housingTypes: ['apartment'],
        deals: ['jeonse'],
        budget: { maxSale: null, maxDeposit: 30000, maxMonthlyRent: null },
        minFloorSpace: null,
        maxFloorSpace: null,
        commutes: [],
        hideTraps: true,
      },
      filterResult: { urlChanged: false, navigationStrategy: 'none', url: 'https://fin.land.naver.com/map' },
      commuteResult: null,
      commuteError: null,
    });

    await user.type(
      screen.getByRole('textbox', { name: /OptiHome에게 질문하기/i }),
      '지금 화면에 미끼매물 있어?',
    );
    await user.click(screen.getByRole('button', { name: /^전송$/i }));

    await waitFor(() => {
      expect(onSendMessage).toHaveBeenCalledTimes(1);
    });
    const sentHistory = onSendMessage.mock.calls[0]?.[0]?.history ?? [];
    expect(sentHistory.length).toBeGreaterThanOrEqual(2);
    expect(sentHistory[0]?.role).toBe('user');
    for (let i = 1; i < sentHistory.length; i += 1) {
      expect(sentHistory[i]?.role).not.toBe(sentHistory[i - 1]?.role);
    }
  });
});
