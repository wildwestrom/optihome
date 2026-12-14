import {
  API_KEY_NAMES,
  type ApiKeys,
  type StorageAreaLike,
  getEffectiveApiKeys,
  seedApiKeysIfMissing,
} from '../shared/config/apiKeys';
import {
  type ExtensionResponse,
  isExtensionRequest,
} from '../shared/messaging/protocol';
import { computeCommuteOverlay } from './services/commuteIsochroneService';

export interface BackgroundRouterDeps {
  readonly storage: StorageAreaLike;
  readonly devSeedKeys: ApiKeys;
  readonly openOptionsPage: () => Promise<void>;
  readonly now?: () => number;
  readonly fetchFn?: typeof fetch;
}

export interface BackgroundRouter {
  initialize(): Promise<void>;
  handleMessage(message: unknown): Promise<ExtensionResponse>;
}

export function createBackgroundRouter(deps: BackgroundRouterDeps): BackgroundRouter {
  const now = deps.now ?? (() => Date.now());

  return {
    async initialize(): Promise<void> {
      await seedApiKeysIfMissing(deps.storage, deps.devSeedKeys);
    },

    async handleMessage(message: unknown): Promise<ExtensionResponse> {
      if (!isExtensionRequest(message)) {
        return { ok: false, error: 'Unsupported extension message.' };
      }

      switch (message.type) {
        case 'PING': {
          await seedApiKeysIfMissing(deps.storage, deps.devSeedKeys);
          const keys = await getEffectiveApiKeys(deps.storage);
          return {
            ok: true,
            type: 'PONG',
            workerReady: true,
            configuredKeyCount: Object.keys(keys).length,
            totalKeyCount: API_KEY_NAMES.length,
            bridgeStatus: message.bridgeStatus,
            timestamp: now(),
          };
        }
        case 'OPEN_OPTIONS': {
          await deps.openOptionsPage();
          return { ok: true, type: 'OPTIONS_OPENED' };
        }
        case 'COMPUTE_COMMUTE_OVERLAY': {
          await seedApiKeysIfMissing(deps.storage, deps.devSeedKeys);
          const keys = await getEffectiveApiKeys(deps.storage);
          try {
            const overlay = await computeCommuteOverlay(message.constraints, keys, {
              fetchFn: deps.fetchFn,
              now: () => new Date(now()),
            });
            return {
              ok: true,
              type: 'COMMUTE_OVERLAY_RESULT',
              overlay,
            };
          } catch (err) {
            return {
              ok: false,
              error: err instanceof Error ? err.message : String(err),
            };
          }
        }
      }
    },
  };
}
