import {
  BRIDGE_CHANNEL,
  type BridgeIsochronesResponse,
  type BridgeIsochronesResult,
  type BridgePongResponse,
  getPostMessageTargetOrigin,
  isBridgeRequest,
} from '../shared/messaging/protocol';
import type { NaverWindow } from './naverMapLocator';
import { createNaverMapOverlayManager } from './naverMapOverlay';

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

/**
 * Installs the MAIN-world message listener on `win` so the isolated content script
 * can verify connectivity and render/clear native Naver Maps isochrone polygons.
 */
export function installMainWorldBridge(win: Window = window): () => void {
  const overlayManager = createNaverMapOverlayManager(win, win.document);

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
    }
  };

  win.addEventListener('message', onMessage);
  return () => {
    win.removeEventListener('message', onMessage);
    overlayManager.clear();
  };
}
