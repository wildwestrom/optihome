import {
  BRIDGE_CHANNEL,
  type BridgeIsochronesResponse,
  type BridgeIsochronesResult,
  type BridgeListingBatchEvent,
  type BridgeListingsResultResponse,
  type BridgeNavigateFilterUrlResponse,
  type BridgeNavigateFilterUrlResult,
  type BridgePongResponse,
  type BridgeViewportOcclusionResponse,
  getPostMessageTargetOrigin,
  isBridgeRequest,
} from '../shared/messaging/protocol';
import { installFetchInterceptor } from './fetchInterceptor';
import { navigateFilterUrl } from './naverFilterNavigator';
import type { NaverWindow } from './naverMapLocator';
import { createNaverMapOverlayManager } from './naverMapOverlay';
import { createNaverMapViewportController } from './naverMapViewport';
import {
  createViewportPrescreener,
  type ViewportPrescreener,
} from './viewportPrescreener';

function hasNaverMaps(win: Window): boolean {
  const naverWin = win as NaverWindow;
  return Boolean(naverWin.naver && naverWin.naver.maps);
}

function postIsochronesResult(
  win: Window,
  targetOrigin: string,
  requestId: string,
  result: BridgeIsochronesResult,
): void {
  const response: BridgeIsochronesResponse = {
    channel: BRIDGE_CHANNEL,
    direction: 'from-main',
    requestId,
    type: 'BRIDGE_ISOCHRONES_RESULT',
    ok: result.ok,
    mapFound: result.mapFound,
    renderedPolygonCount: result.renderedPolygonCount,
    ...(result.error ? { error: result.error } : {}),
  };
  win.postMessage(response, targetOrigin);
}

function postNavigateFilterUrlResult(
  win: Window,
  targetOrigin: string,
  requestId: string,
  result: BridgeNavigateFilterUrlResult,
): void {
  const response: BridgeNavigateFilterUrlResponse = {
    channel: BRIDGE_CHANNEL,
    direction: 'from-main',
    requestId,
    type: 'BRIDGE_NAVIGATE_FILTER_URL_RESULT',
    ok: result.ok,
    strategy: result.strategy,
    href: result.href,
    ...(result.error ? { error: result.error } : {}),
  };
  win.postMessage(response, targetOrigin);
}

/**
 * Installs the MAIN-world message listener and passive fetch interceptor on `win`
 * so the isolated content script can verify connectivity, render/clear native
 * Naver Maps isochrone polygons, navigate filter URLs, and receive normalized
 * listing payloads.
 */
export function installMainWorldBridge(win: Window = window): () => void {
  const viewportController = createNaverMapViewportController(win, win.document);
  const overlayManager = createNaverMapOverlayManager(win, win.document, {
    getFitBoundsMargin: () => viewportController.getFitBoundsMargin(),
  });
  const rawFetch = typeof win.fetch === 'function' ? win.fetch.bind(win) : null;
  let prescreener: ViewportPrescreener | null = null;

  const fetchInterceptor = installFetchInterceptor(
    win,
    (records) => {
      const event: BridgeListingBatchEvent = {
        channel: BRIDGE_CHANNEL,
        direction: 'from-main',
        type: 'BRIDGE_LISTING_BATCH',
        records,
      };
      win.postMessage(event, getPostMessageTargetOrigin(win));
    },
    {
      onViewportQuery: (query) => {
        prescreener?.schedule(query);
      },
    },
  );

  if (rawFetch) {
    prescreener = createViewportPrescreener({
      fetchFn: rawFetch,
      onBatch: (records) => {
        fetchInterceptor.ingestExternalRecords(records);
      },
    });
  }

  const onMessage = (event: MessageEvent): void => {
    if (event.source && event.source !== win) {
      return;
    }
    if (!isBridgeRequest(event.data)) {
      return;
    }

    const targetOrigin = getPostMessageTargetOrigin(win);

    switch (event.data.type) {
      case 'BRIDGE_PING': {
        const response: BridgePongResponse = {
          channel: BRIDGE_CHANNEL,
          direction: 'from-main',
          requestId: event.data.requestId,
          type: 'BRIDGE_PONG',
          ok: true,
          href: win.location.href,
          naverMapsAvailable: hasNaverMaps(win),
        };
        win.postMessage(response, targetOrigin);
        break;
      }

      case 'BRIDGE_RENDER_ISOCHRONES': {
        viewportController.ensureAttached();
        const result = overlayManager.render(
          event.data.overlay,
          event.data.fitMap ?? true,
        );
        postIsochronesResult(win, targetOrigin, event.data.requestId, result);
        break;
      }

      case 'BRIDGE_CLEAR_ISOCHRONES': {
        const result = overlayManager.clear();
        postIsochronesResult(win, targetOrigin, event.data.requestId, result);
        break;
      }

      case 'BRIDGE_NAVIGATE_FILTER_URL': {
        const requestId = event.data.requestId;
        void navigateFilterUrl(win, event.data.url).then((result) => {
          viewportController.ensureAttached();
          postNavigateFilterUrlResult(win, targetOrigin, requestId, result);
        });
        break;
      }

      case 'BRIDGE_SYNC_LISTINGS': {
        const response: BridgeListingsResultResponse = {
          channel: BRIDGE_CHANNEL,
          direction: 'from-main',
          requestId: event.data.requestId,
          type: 'BRIDGE_LISTINGS_RESULT',
          ok: true,
          records: fetchInterceptor.getBufferedRecords(),
        };
        win.postMessage(response, targetOrigin);
        break;
      }

      case 'BRIDGE_SET_VIEWPORT_OCCLUSION': {
        const result = viewportController.setChatPanelOcclusion(event.data.panelLeftPx);
        const response: BridgeViewportOcclusionResponse = {
          channel: BRIDGE_CHANNEL,
          direction: 'from-main',
          requestId: event.data.requestId,
          type: 'BRIDGE_VIEWPORT_OCCLUSION_RESULT',
          ok: result.ok,
          mapFound: result.mapFound,
          refreshed: result.refreshed,
        };
        win.postMessage(response, targetOrigin);
        break;
      }
    }
  };

  win.addEventListener('message', onMessage);
  return () => {
    win.removeEventListener('message', onMessage);
    prescreener?.stop();
    fetchInterceptor.uninstall();
    overlayManager.clear();
    viewportController.uninstall();
  };
}
