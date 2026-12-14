import { describe, expect, it, vi } from 'vitest';
import { createCommuteConstraint } from '../shared/domain/commute';
import type { CommuteOverlayState } from '../shared/geo/isochrone';
import type { BridgeClient } from '../shared/messaging/bridgeClient';
import type { ExtensionRequest, ExtensionResponse } from '../shared/messaging/protocol';
import { createContentCoordinator } from './coordinator';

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
  };
}

describe('content coordinator commute overlay flow', () => {
  it('clears overlays without calling background when constraints are empty', async () => {
    const bridgeClient = createMockBridgeClient();
    const sendToBackground = vi.fn<(req: ExtensionRequest) => Promise<ExtensionResponse>>();
    const coordinator = createContentCoordinator({ bridgeClient, sendToBackground });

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

    const coordinator = createContentCoordinator({ bridgeClient, sendToBackground });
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

    const coordinator = createContentCoordinator({ bridgeClient, sendToBackground });
    const result = await coordinator.applyCommuteConstraints([
      createCommuteConstraint({ label: '강남역', maxTravelMinutes: 15, priority: 'required' }),
      createCommuteConstraint({ label: '부산역', maxTravelMinutes: 15, priority: 'required' }),
    ]);

    expect(bridgeClient.renderIsochrones).not.toHaveBeenCalled();
    expect(bridgeClient.clearIsochrones).toHaveBeenCalledTimes(1);
    expect(result.overlay.requiredIntersectionEmpty).toBe(true);
    expect(result.bridgeResult.renderedPolygonCount).toBe(0);
  });
});
