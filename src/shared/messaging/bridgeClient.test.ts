import { afterEach, describe, expect, it } from 'vitest';
import { createBridgeClient } from './bridgeClient';
import { BRIDGE_CHANNEL, isBridgeRequest } from './protocol';
import { installMainWorldBridge } from '../../main-world/bridge';

describe('content <-> MAIN-world bridge messaging', () => {
  let cleanup: (() => void) | undefined;

  afterEach(() => {
    cleanup?.();
    cleanup = undefined;
    delete (window as unknown as Record<string, unknown>).naver;
    delete (window as unknown as Record<string, unknown>).mainMap;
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

  it('renders and clears native isochrone polygons across the MAIN-world bridge', async () => {
    const detached: boolean[] = [];
    class FakeLatLng {
      constructor(
        public readonly lat: number,
        public readonly lng: number,
      ) {}
    }
    class FakeLatLngBounds {
      constructor(
        public readonly sw: FakeLatLng,
        public readonly ne: FakeLatLng,
      ) {}
    }
    class FakePolygon {
      setMap(map: unknown) {
        if (map === null) detached.push(true);
      }
    }
    const fakeMap = {
      fitBounds: () => undefined,
      setCenter: () => undefined,
    };

    (window as unknown as Record<string, unknown>).naver = {
      maps: {
        LatLng: FakeLatLng,
        LatLngBounds: FakeLatLngBounds,
        Polygon: FakePolygon,
      },
    };
    (window as unknown as Record<string, unknown>).mainMap = { map: fakeMap };

    cleanup = installMainWorldBridge(window);
    const client = createBridgeClient(window, { timeoutMs: 200 });

    const renderResult = await client.renderIsochrones({
      requiredZone: {
        type: 'Polygon',
        coordinates: [
          [
            [127.0, 37.5],
            [127.1, 37.5],
            [127.1, 37.6],
            [127.0, 37.5],
          ],
        ],
      },
      requiredIntersectionEmpty: false,
      preferredOverlays: [],
      fitBounds: { south: 37.5, west: 127.0, north: 37.6, east: 127.1 },
    });

    expect(renderResult).toEqual({
      ok: true,
      mapFound: true,
      renderedPolygonCount: 1,
    });

    const clearResult = await client.clearIsochrones();
    expect(clearResult).toEqual({
      ok: true,
      mapFound: true,
      renderedPolygonCount: 0,
    });
    expect(detached).toEqual([true]);
  });

  it('rejects malformed BRIDGE_RENDER_ISOCHRONES payloads at the protocol boundary', () => {
    expect(
      isBridgeRequest({
        channel: BRIDGE_CHANNEL,
        direction: 'to-main',
        requestId: 'req-bad',
        type: 'BRIDGE_RENDER_ISOCHRONES',
        overlay: { requiredZone: null },
      }),
    ).toBe(false);
  });

  it('navigates filter URL across the MAIN-world bridge via soft SPA navigation', async () => {
    const initialHref = window.location.href;
    cleanup = installMainWorldBridge(window);
    const client = createBridgeClient(window, { timeoutMs: 200 });

    const nextUrl = new URL('/map?realEstateTypes=A01&tradeTypes=B1', initialHref).toString();
    const result = await client.navigateFilterUrl(nextUrl);

    expect(result.ok).toBe(true);
    expect(result.strategy).toBe('history-popstate');
    expect(result.href).toBe(nextUrl);
    expect(window.location.href).toBe(nextUrl);

    window.history.replaceState(null, '', initialHref);
  });
});
