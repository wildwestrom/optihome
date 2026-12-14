import {
  BRIDGE_CHANNEL,
  type BridgePongResponse,
  getPostMessageTargetOrigin,
  isBridgeRequest,
} from '../shared/messaging/protocol';

interface NaverWindow extends Window {
  naver?: {
    maps?: unknown;
  };
}

function hasNaverMaps(win: Window): boolean {
  const naverWin = win as NaverWindow;
  return Boolean(naverWin.naver && naverWin.naver.maps);
}

/**
 * Installs the MAIN-world message listener on `win` so the isolated content script
 * can verify connectivity and (in later tickets) access Naver Maps & fetch payloads.
 */
export function installMainWorldBridge(win: Window = window): () => void {
  const onMessage = (event: MessageEvent): void => {
    if (event.source && event.source !== win) {
      return;
    }
    if (!isBridgeRequest(event.data)) {
      return;
    }

    if (event.data.type === 'BRIDGE_PING') {
      const response: BridgePongResponse = {
        channel: BRIDGE_CHANNEL,
        direction: 'from-main',
        requestId: event.data.requestId,
        type: 'BRIDGE_PONG',
        ok: true,
        href: win.location.href,
        naverMapsAvailable: hasNaverMaps(win),
      };
      win.postMessage(response, getPostMessageTargetOrigin(win));
    }
  };

  win.addEventListener('message', onMessage);
  return () => {
    win.removeEventListener('message', onMessage);
  };
}
