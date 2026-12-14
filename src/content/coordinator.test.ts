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
    expect(applyResult.url).toContain('warrantPriceMax=5000');
    expect(applyResult.url).toContain('rentPriceMax=100');
    expect(applyResult.url).toContain('spaceMin=33');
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
      requiredIntersectionEmpty: false,
      preferredOverlays: [],
      fitBounds: null,
    });
  });
});
