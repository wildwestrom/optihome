import { afterEach, describe, expect, it, vi } from 'vitest';
import { createBridgeClient } from './bridgeClient';
import { BRIDGE_CHANNEL, isBridgeEvent, isBridgeRequest } from './protocol';
import { installMainWorldBridge } from '../../main-world/bridge';
import type { InterceptedListingRecord } from '../naverLand/listingPayload';

describe('content <-> MAIN-world bridge messaging', () => {
  const originalFetch = window.fetch;
  let cleanup: (() => void) | undefined;

  afterEach(() => {
    cleanup?.();
    cleanup = undefined;
    window.fetch = originalFetch;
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

  it('streams passively intercepted fetch listings and replays buffered records on BRIDGE_SYNC_LISTINGS', async () => {
    window.fetch = vi.fn(async () => {
      return new Response(
        JSON.stringify({
          result: {
            list: [
              {
                articleNo: '2500888777',
                complexNo: '102378',
                realEstateTypeCode: 'A01',
                tradeTypeCode: 'B2',
                dealOrWarrantPrc: 500,
                rentPrc: 80,
                area2: 33,
                floorInfo: '반지하/4',
                latitude: 37.5,
                longitude: 127.05,
              },
            ],
          },
        }),
        { status: 200, headers: { 'content-type': 'application/json' } },
      );
    }) as unknown as typeof window.fetch;

    cleanup = installMainWorldBridge(window);
    const client = createBridgeClient(window, { timeoutMs: 200 });

    const received: InterceptedListingRecord[][] = [];
    const unsubscribe = client.onListingBatch((records) => {
      received.push([...records]);
    });

    await window.fetch('https://fin.land.naver.com/front-api/v1/article/list?complexNo=102378');

    await vi.waitFor(() => {
      expect(received).toHaveLength(1);
    });
    expect(received[0]![0]!.articleId).toBe('2500888777');
    expect(received[0]![0]!.floorKind).toBe('basement');

    const synced = await client.syncInterceptedListings();
    expect(synced).toHaveLength(1);
    expect(synced[0]!.articleId).toBe('2500888777');

    unsubscribe();
  });

  it('rejects malformed BRIDGE_LISTING_BATCH payloads missing rawDescription, source, or valid coordinates', () => {
    const baseRecord = {
      articleId: '1',
      complexId: null,
      complexName: null,
      title: null,
      coordinates: { lat: 37.5, lng: 127.0 },
      listing: {
        housingType: 'apartment',
        deal: 'wolse',
        amountManwon: 1000,
        monthlyRentManwon: 50,
        floorSpace: 33,
        locationId: 1,
      },
      floorKind: 'standard',
      floorInfo: null,
      maintenanceFeeManwon: null,
      hasShortTermKeyword: false,
      hasPartialUnitKeyword: false,
      rawDescription: 'ok',
      source: 'fetch',
    };

    expect(
      isBridgeEvent({
        channel: BRIDGE_CHANNEL,
        direction: 'from-main',
        type: 'BRIDGE_LISTING_BATCH',
        records: [{ ...baseRecord, rawDescription: undefined }],
      }),
    ).toBe(false);

    expect(
      isBridgeEvent({
        channel: BRIDGE_CHANNEL,
        direction: 'from-main',
        type: 'BRIDGE_LISTING_BATCH',
        records: [{ ...baseRecord, source: 'invalid' }],
      }),
    ).toBe(false);

    expect(
      isBridgeEvent({
        channel: BRIDGE_CHANNEL,
        direction: 'from-main',
        type: 'BRIDGE_LISTING_BATCH',
        records: [{ ...baseRecord, coordinates: { lat: 'bad', lng: 127.0 } }],
      }),
    ).toBe(false);
  });

  it('forwards BRIDGE_SET_VIEWPORT_OCCLUSION across the bridge to clip bounds and pad fitBounds', async () => {
    const trigger = vi.fn();
    const fitBounds = vi.fn();
    const mapEl = document.createElement('div');
    mapEl.id = 'main_map';
    mapEl.getBoundingClientRect = () =>
      ({
        left: 60,
        right: 1280,
        width: 1220,
        top: 64,
        bottom: 889,
        height: 825,
        x: 60,
        y: 64,
        toJSON: () => ({}),
      }) as DOMRect;
    document.body.innerHTML = '';
    document.body.appendChild(mapEl);
    Object.defineProperty(window, 'innerWidth', { value: 1104, configurable: true });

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
      setMap() {
        return undefined;
      }
    }
    const fakeMap = {
      fitBounds,
      setCenter: () => undefined,
      getElement: () => mapEl,
    };
    const fakeMainMap = {
      map: fakeMap,
      getBoundsPosition: () => ({ left: 127.0, right: 127.2, top: 37.6, bottom: 37.4 }),
    };

    (window as unknown as Record<string, unknown>).naver = {
      maps: {
        LatLng: FakeLatLng,
        LatLngBounds: FakeLatLngBounds,
        Polygon: FakePolygon,
        Event: { trigger },
      },
    };
    (window as unknown as Record<string, unknown>).mainMap = fakeMainMap;

    cleanup = installMainWorldBridge(window);
    const client = createBridgeClient(window, { timeoutMs: 200 });

    const res = await client.setViewportOcclusion(704);
    expect(res).toEqual({ ok: true, mapFound: true, refreshed: true });
    expect(trigger).toHaveBeenCalledWith(fakeMap, 'idle');
    expect(fakeMainMap.getBoundsPosition().right).toBeCloseTo(127.0 + 0.2 * (632 / 1220), 6);

    await client.renderIsochrones({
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
    expect(fitBounds.mock.calls[0]?.[1]).toEqual({ top: 48, right: 636, bottom: 48, left: 48 });

    const closeRes = await client.setViewportOcclusion(null);
    expect(closeRes).toEqual({ ok: true, mapFound: true, refreshed: true });
    expect(fakeMainMap.getBoundsPosition().right).toBe(127.2);
  });
});
