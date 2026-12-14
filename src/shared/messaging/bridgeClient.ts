import {
  BRIDGE_CHANNEL,
  type BridgePingRequest,
  type BridgePingResult,
  getPostMessageTargetOrigin,
  isBridgeResponse,
} from './protocol';

export interface BridgeClientOptions {
  readonly timeoutMs?: number;
}

export interface BridgeClient {
  ping(): Promise<BridgePingResult>;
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

  return {
    ping(): Promise<BridgePingResult> {
      const requestId = nextRequestId();

      return new Promise<BridgePingResult>((resolve) => {
        let settled = false;

        const finish = (result: BridgePingResult): void => {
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
          if (!isBridgeResponse(event.data)) {
            return;
          }
          if (event.data.requestId !== requestId) {
            return;
          }
          finish({
            ok: true,
            href: event.data.href,
            naverMapsAvailable: event.data.naverMapsAvailable,
          });
        };

        const timer = win.setTimeout(() => {
          finish({
            ok: false,
            naverMapsAvailable: false,
            error: `MAIN-world bridge timed out after ${timeoutMs}ms`,
          });
        }, timeoutMs);

        win.addEventListener('message', onMessage);

        const request: BridgePingRequest = {
          channel: BRIDGE_CHANNEL,
          direction: 'to-main',
          requestId,
          type: 'BRIDGE_PING',
        };
        win.postMessage(request, getPostMessageTargetOrigin(win));
      });
    },
  };
}
