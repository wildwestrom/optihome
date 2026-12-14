import { describe, expect, it, vi } from 'vitest';
import { createCommuteConstraint } from '../shared/domain/commute';
import { createEmptySearchCriteria, type SearchCriteria } from '../shared/domain/criteria';
import type { CommuteOverlayState } from '../shared/geo/isochrone';
import type { BridgeClient } from '../shared/messaging/bridgeClient';
import type { ExtensionRequest, ExtensionResponse } from '../shared/messaging/protocol';
import { createContentCoordinator } from './coordinator';
import { createNaverLandFilterController } from './naverLand/filterController';
import type { ListingMonitor } from './naverLand/listingMonitor';

function createMockBridgeClient(): BridgeClient {
  return {
    ping: vi.fn().mockResolvedValue({ ok: true, naverMapsAvailable: true }),
    renderIsochrones: vi.fn().mockResolvedValue({
      ok: true,
      mapFound: true,
      renderedPolygonCount: 1,
    }),
    clearIsochrones: vi.fn().mockResolvedValue({
      ok: true,
      mapFound: true,
      renderedPolygonCount: 0,
    }),
    navigateFilterUrl: vi.fn().mockResolvedValue({
      ok: true,
      strategy: 'history-popstate',
      href: 'https://fin.land.naver.com/map',
    }),
    syncInterceptedListings: vi.fn().mockResolvedValue([]),
    setChatPanelLeftEdge: vi.fn().mockResolvedValue({ mapFound: true, refreshed: false }),
    onListingBatch: vi.fn().mockReturnValue(() => undefined),
  };
}

function createTestFilterController(
  bridgeClient: BridgeClient,
  getHref: () => string = () => 'https://fin.land.naver.com/map',
) {
  return createNaverLandFilterController({
    getHref,
    doc: document,
    bridgeClient,
  });
}

describe('content coordinator commute overlay flow', () => {
  it('clears overlays without calling background when constraints are empty', async () => {
    const bridgeClient = createMockBridgeClient();
    const sendToBackground = vi.fn<(req: ExtensionRequest) => Promise<ExtensionResponse>>();
    const coordinator = createContentCoordinator({
      bridgeClient,
      sendToBackground,
      filterController: createTestFilterController(bridgeClient),
    });

    const result = await coordinator.applyCommuteConstraints([]);

    expect(sendToBackground).not.toHaveBeenCalled();
    expect(bridgeClient.clearIsochrones).toHaveBeenCalledTimes(1);
    expect(result.overlay.requiredZone).toBeNull();
    expect(result.overlay.requiredIntersectionEmpty).toBe(false);
  });

  it('requests overlay from background and renders polygons via MAIN-world bridge', async () => {
    const bridgeClient = createMockBridgeClient();
    const overlay: CommuteOverlayState = {
      requiredZone: {
        type: 'Polygon',
        coordinates: [
          [
            [127.0, 37.48],
            [127.1, 37.48],
            [127.1, 37.55],
            [127.0, 37.55],
            [127.0, 37.48],
          ],
        ],
      },
      requiredIntersectionEmpty: false,
      preferredOverlays: [],
      fitBounds: { south: 37.48, west: 127.0, north: 37.55, east: 127.1 },
    };
    const sendToBackground = vi
      .fn<(req: ExtensionRequest) => Promise<ExtensionResponse>>()
      .mockResolvedValue({
        ok: true,
        type: 'COMMUTE_OVERLAY_RESULT',
        overlay,
      });

    const coordinator = createContentCoordinator({
      bridgeClient,
      sendToBackground,
      filterController: createTestFilterController(bridgeClient),
    });
    const constraints = [
      createCommuteConstraint({ label: '강남역', maxTravelMinutes: 30, priority: 'required' }),
    ];

    const result = await coordinator.applyCommuteConstraints(constraints);

    expect(sendToBackground).toHaveBeenCalledWith({
      type: 'COMPUTE_COMMUTE_OVERLAY',
      constraints,
    });
    expect(bridgeClient.renderIsochrones).toHaveBeenCalledWith(overlay, { fitMap: true });
    expect(result.overlay).toEqual(overlay);
    expect(result.bridgeResult.renderedPolygonCount).toBe(1);
  });

  it('clears stale map polygons and surfaces empty required intersection cleanly', async () => {
    const bridgeClient = createMockBridgeClient();
    const emptyOverlay: CommuteOverlayState = {
      requiredZone: null,
      requiredIntersectionEmpty: true,
      preferredOverlays: [],
      fitBounds: null,
    };
    const sendToBackground = vi
      .fn<(req: ExtensionRequest) => Promise<ExtensionResponse>>()
      .mockResolvedValue({
        ok: true,
        type: 'COMMUTE_OVERLAY_RESULT',
        overlay: emptyOverlay,
      });

    const coordinator = createContentCoordinator({
      bridgeClient,
      sendToBackground,
      filterController: createTestFilterController(bridgeClient),
    });
    const result = await coordinator.applyCommuteConstraints([
      createCommuteConstraint({ label: '강남역', maxTravelMinutes: 15, priority: 'required' }),
      createCommuteConstraint({ label: '부산역', maxTravelMinutes: 15, priority: 'required' }),
    ]);

    expect(bridgeClient.renderIsochrones).not.toHaveBeenCalled();
    expect(bridgeClient.clearIsochrones).toHaveBeenCalledTimes(1);
    expect(result.overlay.requiredIntersectionEmpty).toBe(true);
    expect(result.bridgeResult.renderedPolygonCount).toBe(0);
  });

  it('syncs manual URL filters and applies SearchCriteria through the filter controller', async () => {
    let href =
      'https://fin.land.naver.com/map?center=37.5-127.0&realEstateTypes=A01&tradeTypes=B1&warrantPriceMax=35000';
    const bridgeClient = createMockBridgeClient();
    bridgeClient.navigateFilterUrl = vi.fn(async (url: string) => {
      href = url;
      return { ok: true, strategy: 'next-router' as const, href };
    });

    const filterController = createNaverLandFilterController({
      getHref: () => href,
      doc: document,
      bridgeClient,
    });
    const coordinator = createContentCoordinator({
      bridgeClient,
      sendToBackground: vi.fn(),
      filterController,
    });

    const existing: SearchCriteria = {
      ...createEmptySearchCriteria(),
      commutes: [
        createCommuteConstraint({ label: '강남역', maxTravelMinutes: 25, priority: 'required' }),
      ],
      hideTraps: true,
    };

    const synced = coordinator.syncCriteriaFromUrl(existing);
    expect(synced.housingTypes).toEqual(['apartment']);
    expect(synced.deals).toEqual(['jeonse']);
    expect(synced.budget.maxDeposit).toBe(35000);
    expect(synced.commutes).toEqual(existing.commutes);
    expect(synced.hideTraps).toBe(true);

    const updated: SearchCriteria = {
      ...synced,
      deals: ['wolse'],
      budget: { maxSale: null, maxDeposit: 5000, maxMonthlyRent: 100 },
      minFloorSpace: 33,
    };
    const applyResult = await coordinator.applySearchCriteria(updated);

    expect(applyResult.urlChanged).toBe(true);
    expect(applyResult.navigationStrategy).toBe('next-router');
    expect(applyResult.url).toContain('tradeTypes=B2');
    expect(applyResult.url).toContain('warrantyPrice=0-50000000');
    expect(applyResult.url).toContain('rentPrice=0-1000000');
    expect(applyResult.url).toContain('space=33-Infinity');
    expect(applyResult.url).toContain('exclusiveSpaceMode=true');
  });

  it('propagates commute overlays and hideTraps toggles to the listing monitor', async () => {
    const bridgeClient = createMockBridgeClient();
    const overlay: CommuteOverlayState = {
      requiredZone: {
        type: 'Polygon',
        coordinates: [
          [
            [127.0, 37.48],
            [127.1, 37.48],
            [127.1, 37.55],
            [127.0, 37.55],
            [127.0, 37.48],
          ],
        ],
      },
      requiredIntersectionEmpty: false,
      preferredOverlays: [],
      fitBounds: { south: 37.48, west: 127.0, north: 37.55, east: 127.1 },
    };
    const sendToBackground = vi
      .fn<(req: ExtensionRequest) => Promise<ExtensionResponse>>()
      .mockResolvedValue({
        ok: true,
        type: 'COMMUTE_OVERLAY_RESULT',
        overlay,
      });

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
      sendToBackground,
      filterController: createTestFilterController(bridgeClient),
      listingMonitor,
    });

    await coordinator.applyCommuteConstraints([
      createCommuteConstraint({ label: '강남역', maxTravelMinutes: 30, priority: 'required' }),
    ]);
    expect(listingMonitor.setCommuteOverlay).toHaveBeenCalledWith(overlay);

    coordinator.setHideTraps(true);
    expect(listingMonitor.setHideTraps).toHaveBeenCalledWith(true);

    await coordinator.applySearchCriteria({
      ...createEmptySearchCriteria(),
      hideTraps: false,
    });
    expect(listingMonitor.setHideTraps).toHaveBeenCalledWith(false);

    await coordinator.clearCommuteOverlay();
    expect(listingMonitor.setCommuteOverlay).toHaveBeenLastCalledWith({
      requiredZone: null,
      requiredOverlays: [],
      requiredIntersectionEmpty: false,
      preferredOverlays: [],
      fitBounds: null,
    });
  });

  it('syncs URL filters before a chat turn, applies CriteriaPatch, updates filters, overlays, and listing dimming', async () => {
    let href =
      'https://fin.land.naver.com/map?center=37.5-127.0&realEstateTypes=A01&tradeTypes=B1&warrantPriceMax=40000';
    const bridgeClient = createMockBridgeClient();
    bridgeClient.navigateFilterUrl = vi.fn(async (url: string) => {
      href = url;
      return { ok: true, strategy: 'next-router' as const, href };
    });

    const overlay: CommuteOverlayState = {
      requiredZone: {
        type: 'Polygon',
        coordinates: [
          [
            [127.0, 37.48],
            [127.1, 37.48],
            [127.1, 37.55],
            [127.0, 37.55],
            [127.0, 37.48],
          ],
        ],
      },
      requiredIntersectionEmpty: false,
      preferredOverlays: [],
      fitBounds: { south: 37.48, west: 127.0, north: 37.55, east: 127.1 },
    };

    const sendToBackground = vi
      .fn<(req: ExtensionRequest) => Promise<ExtensionResponse>>()
      .mockImplementation(async (req) => {
        if (req.type === 'CHAT_TURN') {
          return {
            ok: true,
            type: 'CHAT_TURN_RESULT',
            reply: '강남역 30분 이내 조건과 함정 매물 숨김을 추가했습니다.',
            patch: {
              minFloorSpace: { kind: 'set', value: 59 },
              commutes: {
                upserts: [
                  createCommuteConstraint({
                    label: '강남역',
                    maxTravelMinutes: 30,
                    priority: 'required',
                  }),
                ],
              },
              hideTraps: true,
            },
          };
        }
        if (req.type === 'COMPUTE_COMMUTE_OVERLAY') {
          return {
            ok: true,
            type: 'COMMUTE_OVERLAY_RESULT',
            overlay,
          };
        }
        throw new Error(`Unexpected request: ${req.type}`);
      });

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
      sendToBackground,
      filterController: createNaverLandFilterController({
        getHref: () => href,
        doc: document,
        bridgeClient,
      }),
      listingMonitor,
    });

    const result = await coordinator.runChatTurn({
      userMessage: '강남역 30분 이내로 59제곱미터 이상만 보여주고 함정 매물은 숨겨줘',
      history: [],
      currentCriteria: createEmptySearchCriteria(),
    });

    // Pre-turn URL sync should have captured manual URL filters before sending to Gemini
    expect(sendToBackground).toHaveBeenCalledWith(
      expect.objectContaining({
        type: 'CHAT_TURN',
        currentCriteria: expect.objectContaining({
          housingTypes: ['apartment'],
          deals: ['jeonse'],
          budget: { maxSale: null, maxDeposit: 40000, maxMonthlyRent: null },
        }),
      }),
    );

    // Patch applied incrementally on top of URL-synced criteria
    expect(result.nextCriteria.housingTypes).toEqual(['apartment']);
    expect(result.nextCriteria.deals).toEqual(['jeonse']);
    expect(result.nextCriteria.budget.maxDeposit).toBe(40000);
    expect(result.nextCriteria.minFloorSpace).toBe(59);
    expect(result.nextCriteria.hideTraps).toBe(true);
    expect(result.nextCriteria.commutes).toHaveLength(1);
    expect(result.commuteError).toBeNull();

    // Filters, isochrones, and listing monitor updated end-to-end
    expect(result.filterResult.url).toContain('space=59-Infinity');
    expect(result.filterResult.url).toContain('exclusiveSpaceMode=true');
    expect(bridgeClient.renderIsochrones).toHaveBeenCalledWith(overlay, { fitMap: true });
    expect(listingMonitor.setHideTraps).toHaveBeenCalledWith(true);
    expect(listingMonitor.setCommuteOverlay).toHaveBeenCalledWith(overlay);
    expect(listingMonitor.refresh).toHaveBeenCalled();
  });

  it('keeps non-commute filters, reverts unapplied commutes on commute API failure, and allows retry', async () => {
    const bridgeClient = createMockBridgeClient();
    let commuteApiReady = false;
    const overlay: CommuteOverlayState = {
      requiredZone: {
        type: 'Polygon',
        coordinates: [
          [
            [127.0, 37.48],
            [127.1, 37.48],
            [127.1, 37.55],
            [127.0, 37.55],
            [127.0, 37.48],
          ],
        ],
      },
      requiredIntersectionEmpty: false,
      preferredOverlays: [],
      fitBounds: { south: 37.48, west: 127.0, north: 37.55, east: 127.1 },
    };

    const sendToBackground = vi
      .fn<(req: ExtensionRequest) => Promise<ExtensionResponse>>()
      .mockImplementation(async (req) => {
        if (req.type === 'CHAT_TURN') {
          return {
            ok: true,
            type: 'CHAT_TURN_RESULT',
            reply: '강남역 30분 이내 조건을 추가했습니다.',
            patch: {
              deals: { kind: 'set', value: ['wolse'] },
              commutes: {
                upserts: [
                  createCommuteConstraint({
                    label: '강남역',
                    maxTravelMinutes: 30,
                    priority: 'required',
                  }),
                ],
              },
            },
          };
        }
        if (commuteApiReady) {
          return {
            ok: true,
            type: 'COMMUTE_OVERLAY_RESULT',
            overlay,
          };
        }
        return {
          ok: false,
          error:
            'Missing required API key(s) for commute isochrones: TRAVELTIME_API_KEY. Configure them in Settings.',
        };
      });

    const coordinator = createContentCoordinator({
      bridgeClient,
      sendToBackground,
      filterController: createTestFilterController(bridgeClient),
    });

    const first = await coordinator.runChatTurn({
      userMessage: '강남역 30분 월세',
      history: [],
      currentCriteria: createEmptySearchCriteria(),
    });

    expect(first.nextCriteria.deals).toEqual(['wolse']);
    expect(first.nextCriteria.commutes).toEqual([]);
    expect(first.commuteResult).toBeNull();
    expect(first.commuteError).toMatch(/TRAVELTIME_API_KEY.*Settings/i);

    // Once keys are configured, retrying the same commute draws the overlay
    commuteApiReady = true;
    const retry = await coordinator.runChatTurn({
      userMessage: '강남역 30분 다시 적용해줘',
      history: [],
      currentCriteria: first.nextCriteria,
    });

    expect(retry.commuteError).toBeNull();
    expect(retry.nextCriteria.commutes).toHaveLength(1);
    expect(bridgeClient.renderIsochrones).toHaveBeenCalledWith(overlay, { fitMap: true });
  });

  it('applies direct chip removal patches and clears commute overlays when the last commute is removed', async () => {
    const bridgeClient = createMockBridgeClient();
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
      sendToBackground: vi.fn(),
      filterController: createTestFilterController(bridgeClient),
      listingMonitor,
    });

    const initial: SearchCriteria = {
      ...createEmptySearchCriteria(),
      commutes: [
        createCommuteConstraint({ label: '강남역', maxTravelMinutes: 30, priority: 'required' }),
      ],
    };

    const result = await coordinator.applyCriteriaChange(
      { commutes: { removeLabels: ['강남역'] } },
      initial,
    );

    expect(result.nextCriteria.commutes).toEqual([]);
    expect(bridgeClient.clearIsochrones).toHaveBeenCalledTimes(1);
    expect(listingMonitor.setCommuteOverlay).toHaveBeenCalledWith({
      requiredZone: null,
      requiredOverlays: [],
      requiredIntersectionEmpty: false,
      preferredOverlays: [],
      fitBounds: null,
    });
    expect(listingMonitor.refresh).toHaveBeenCalled();
  });

  it('attaches a live viewportSnapshot built from listingMonitor evaluations to CHAT_TURN requests', async () => {
    const bridgeClient = createMockBridgeClient();
    const evaluations = new Map([
      [
        'art-1',
        {
          record: {
            articleId: 'art-1',
            complexId: 'c-1',
            complexName: '역삼오피스텔',
            title: null,
            coordinates: { lat: 37.5, lng: 127.03 },
            listing: {
              housingType: 'officetel' as const,
              deal: 'wolse' as const,
              amountManwon: 1000,
              monthlyRentManwon: 55,
              floorSpace: 25,
              locationId: 1,
            },
            floorKind: 'standard' as const,
            floorInfo: '4/10',
            maintenanceFeeManwon: 10,
            hasShortTermKeyword: false,
            hasPartialUnitKeyword: false,
            rawDescription: '전입신고 불가 조건, 즉시입주',
            source: 'fetch' as const,
          },
          listing: {
            housingType: 'officetel' as const,
            deal: 'wolse' as const,
            amountManwon: 1000,
            monthlyRentManwon: 55,
            floorSpace: 25,
            locationId: 1,
          },
          traps: [],
          reachability: 'reachable' as const,
          isFlagged: false,
        },
      ],
    ]);

    const listingMonitor: ListingMonitor = {
      start: vi.fn(),
      stop: vi.fn(),
      ingestRecords: vi.fn(),
      setCommuteOverlay: vi.fn(),
      setHideTraps: vi.fn(),
      refresh: vi.fn(),
      getEvaluations: vi.fn().mockReturnValue(evaluations),
    };

    const sendToBackground = vi
      .fn<(req: ExtensionRequest) => Promise<ExtensionResponse>>()
      .mockResolvedValue({
        ok: true,
        type: 'CHAT_TURN_RESULT',
        reply: '역삼오피스텔은 전입신고 불가 조건이라 주의가 필요해요.',
        patch: {},
      });

    const coordinator = createContentCoordinator({
      bridgeClient,
      sendToBackground,
      filterController: createTestFilterController(bridgeClient),
      listingMonitor,
    });

    await coordinator.runChatTurn({
      userMessage: '지금 화면에 수상한 매물 있어?',
      history: [],
      currentCriteria: createEmptySearchCriteria(),
    });

    expect(sendToBackground).toHaveBeenCalledWith(
      expect.objectContaining({
        type: 'CHAT_TURN',
        viewportSnapshot: expect.objectContaining({
          totalListings: 1,
          flaggedCount: 0,
          sampleListings: [
            expect.objectContaining({
              name: '역삼오피스텔',
              description: '전입신고 불가 조건, 즉시입주',
            }),
          ],
        }),
      }),
    );
  });
});
