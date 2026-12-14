import type { BridgeClient } from '../shared/messaging/bridgeClient';
import type {
  ExtensionRequest,
  ExtensionResponse,
  PongWorkerResponse,
} from '../shared/messaging/protocol';

export interface ContentCoordinatorDeps {
  readonly bridgeClient: BridgeClient;
  readonly sendToBackground: (message: ExtensionRequest) => Promise<ExtensionResponse>;
}

export interface ContentCoordinator {
  checkConnection(): Promise<PongWorkerResponse>;
  openSettings(): Promise<void>;
}

export function createContentCoordinator(deps: ContentCoordinatorDeps): ContentCoordinator {
  return {
    async checkConnection(): Promise<PongWorkerResponse> {
      const bridgeStatus = await deps.bridgeClient.ping();
      const response = await deps.sendToBackground({
        type: 'PING',
        bridgeStatus,
      });
      if (!response.ok || response.type !== 'PONG') {
        throw new Error(response.ok ? 'Unexpected worker response' : response.error);
      }
      return response;
    },

    async openSettings(): Promise<void> {
      const response = await deps.sendToBackground({ type: 'OPEN_OPTIONS' });
      if (!response.ok) {
        throw new Error(response.error);
      }
    },
  };
}
