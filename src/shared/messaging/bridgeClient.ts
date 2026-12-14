import type { CommuteOverlayState } from '../geo/isochrone';
import type { InterceptedListingRecord } from '../naverLand/listingPayload';
import {
  BRIDGE_CHANNEL,
  type BridgeClearIsochronesRequest,
  type BridgeIsochronesResult,
  type BridgeNavigateFilterUrlRequest,
  type BridgeNavigateFilterUrlResult,
  type BridgePingRequest,
  type BridgePingResult,
  type BridgeRenderIsochronesRequest,
  type BridgeRequest,
  type BridgeResponse,
  type BridgeSetViewportOcclusionRequest,
  type BridgeSyncListingsRequest,
  type BridgeViewportOcclusionResult,
  getPostMessageTargetOrigin,
  isBridgeEvent,
  isBridgeResponse,
} from './protocol';

export interface BridgeClientOptions {
  readonly timeoutMs?: number;
}

export interface BridgeClient {
  ping(): Promise<BridgePingResult>;
  renderIsochrones(
    overlay: CommuteOverlayState,
    options?: { readonly fitMap?: boolean },
  ): Promise<BridgeIsochronesResult>;
  clearIsochrones(): Promise<BridgeIsochronesResult>;
  navigateFilterUrl(url: string): Promise<BridgeNavigateFilterUrlResult>;
  syncInterceptedListings(): Promise<readonly InterceptedListingRecord[]>;
  setViewportOcclusion(panelLeftPx: number | null): Promise<BridgeViewportOcclusionResult>;
  onListingBatch(
    listener: (records: readonly InterceptedListingRecord[]) => void,
  ): () => void;
}

let sequence = 0;

function nextRequestId(): string {
  sequence += 1;
  return `optihome-req-${Date.now()}-${sequence}`;
}

export function createBridgeClient(
  win: Window = window,
  options: BridgeClientOptions = {},
): BridgeClient {
  const timeoutMs = options.timeoutMs ?? 1500;

  function sendBridgeRequest<T>(
    buildRequest: (requestId: string) => BridgeRequest,
    mapResponse: (response: BridgeResponse) => T | null,
    onTimeout: () => T,
  ): Promise<T> {
    const requestId = nextRequestId();

    return new Promise<T>((resolve) => {
      let settled = false;

      const finish = (result: T): void => {
        if (settled) {
          return;
        }
        settled = true;
        win.removeEventListener('message', onMessage);
        win.clearTimeout(timer);
        resolve(result);
      };

      const onMessage = (event: MessageEvent): void => {
        if (event.source && event.source !== win) {
          return;
        }
        if (!isBridgeResponse(event.data) || event.data.requestId !== requestId) {
          return;
        }
        const mapped = mapResponse(event.data);
        if (mapped !== null) {
          finish(mapped);
        }
      };

      const timer = win.setTimeout(() => {
        finish(onTimeout());
      }, timeoutMs);

      win.addEventListener('message', onMessage);
      win.postMessage(buildRequest(requestId), getPostMessageTargetOrigin(win));
    });
  }

  function sendIsochronesRequest(
    buildRequest: (
      requestId: string,
    ) => BridgeRenderIsochronesRequest | BridgeClearIsochronesRequest,
  ): Promise<BridgeIsochronesResult> {
    return sendBridgeRequest<BridgeIsochronesResult>(
      buildRequest,
      (response) => {
        if (response.type !== 'BRIDGE_ISOCHRONES_RESULT') {
          return null;
        }
        return {
          ok: response.ok,
          mapFound: response.mapFound,
          renderedPolygonCount: response.renderedPolygonCount,
          ...(response.error ? { error: response.error } : {}),
        };
      },
      () => ({
        ok: false,
        mapFound: false,
        renderedPolygonCount: 0,
        error: `MAIN-world bridge timed out after ${timeoutMs}ms`,
      }),
    );
  }

  return {
    ping(): Promise<BridgePingResult> {
      return sendBridgeRequest<BridgePingResult>(
        (requestId): BridgePingRequest => ({
          channel: BRIDGE_CHANNEL,
          direction: 'to-main',
          requestId,
          type: 'BRIDGE_PING',
        }),
        (response) => {
          if (response.type !== 'BRIDGE_PONG') {
            return null;
          }
          return {
            ok: true,
            href: response.href,
            naverMapsAvailable: response.naverMapsAvailable,
          };
        },
        () => ({
          ok: false,
          naverMapsAvailable: false,
          error: `MAIN-world bridge timed out after ${timeoutMs}ms`,
        }),
      );
    },

    renderIsochrones(
      overlay: CommuteOverlayState,
      renderOptions: { readonly fitMap?: boolean } = {},
    ): Promise<BridgeIsochronesResult> {
      return sendIsochronesRequest((requestId) => ({
        channel: BRIDGE_CHANNEL,
        direction: 'to-main',
        requestId,
        type: 'BRIDGE_RENDER_ISOCHRONES',
        overlay,
        fitMap: renderOptions.fitMap ?? true,
      }));
    },

    clearIsochrones(): Promise<BridgeIsochronesResult> {
      return sendIsochronesRequest((requestId) => ({
        channel: BRIDGE_CHANNEL,
        direction: 'to-main',
        requestId,
        type: 'BRIDGE_CLEAR_ISOCHRONES',
      }));
    },

    navigateFilterUrl(url: string): Promise<BridgeNavigateFilterUrlResult> {
      return sendBridgeRequest<BridgeNavigateFilterUrlResult>(
        (requestId): BridgeNavigateFilterUrlRequest => ({
          channel: BRIDGE_CHANNEL,
          direction: 'to-main',
          requestId,
          type: 'BRIDGE_NAVIGATE_FILTER_URL',
          url,
        }),
        (response) => {
          if (response.type !== 'BRIDGE_NAVIGATE_FILTER_URL_RESULT') {
            return null;
          }
          return {
            ok: response.ok,
            strategy: response.strategy,
            href: response.href,
            ...(response.error ? { error: response.error } : {}),
          };
        },
        () => ({
          ok: false,
          strategy: 'none',
          href: win.location.href,
          error: `MAIN-world bridge timed out after ${timeoutMs}ms`,
        }),
      );
    },

    syncInterceptedListings(): Promise<readonly InterceptedListingRecord[]> {
      return sendBridgeRequest<readonly InterceptedListingRecord[]>(
        (requestId): BridgeSyncListingsRequest => ({
          channel: BRIDGE_CHANNEL,
          direction: 'to-main',
          requestId,
          type: 'BRIDGE_SYNC_LISTINGS',
        }),
        (response) => {
          if (response.type !== 'BRIDGE_LISTINGS_RESULT') {
            return null;
          }
          return response.records;
        },
        () => [],
      );
    },

    setViewportOcclusion(
      panelLeftPx: number | null,
    ): Promise<BridgeViewportOcclusionResult> {
      return sendBridgeRequest<BridgeViewportOcclusionResult>(
        (requestId): BridgeSetViewportOcclusionRequest => ({
          channel: BRIDGE_CHANNEL,
          direction: 'to-main',
          requestId,
          type: 'BRIDGE_SET_VIEWPORT_OCCLUSION',
          panelLeftPx,
        }),
        (response) => {
          if (response.type !== 'BRIDGE_VIEWPORT_OCCLUSION_RESULT') {
            return null;
          }
          return {
            ok: response.ok,
            mapFound: response.mapFound,
            refreshed: response.refreshed,
            ...(response.error ? { error: response.error } : {}),
          };
        },
        () => ({
          ok: false,
          mapFound: false,
          refreshed: false,
          error: `MAIN-world bridge timed out after ${timeoutMs}ms`,
        }),
      );
    },

    onListingBatch(
      listener: (records: readonly InterceptedListingRecord[]) => void,
    ): () => void {
      const onMessage = (event: MessageEvent): void => {
        if (event.source && event.source !== win) {
          return;
        }
        if (!isBridgeEvent(event.data) || event.data.type !== 'BRIDGE_LISTING_BATCH') {
          return;
        }
        listener(event.data.records);
      };
      win.addEventListener('message', onMessage);
      return () => {
        win.removeEventListener('message', onMessage);
      };
    },
  };
}
