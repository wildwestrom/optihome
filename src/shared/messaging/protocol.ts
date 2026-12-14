export const BRIDGE_CHANNEL = 'optihome:main-bridge' as const;

export interface BridgePingResult {
  readonly ok: boolean;
  readonly naverMapsAvailable: boolean;
  readonly href?: string;
  readonly error?: string;
}

export interface BridgePingRequest {
  readonly channel: typeof BRIDGE_CHANNEL;
  readonly direction: 'to-main';
  readonly requestId: string;
  readonly type: 'BRIDGE_PING';
}

export interface BridgePongResponse {
  readonly channel: typeof BRIDGE_CHANNEL;
  readonly direction: 'from-main';
  readonly requestId: string;
  readonly type: 'BRIDGE_PONG';
  readonly ok: true;
  readonly href: string;
  readonly naverMapsAvailable: boolean;
}

export type BridgeRequest = BridgePingRequest;
export type BridgeResponse = BridgePongResponse;

export interface PingWorkerRequest {
  readonly type: 'PING';
  readonly bridgeStatus: BridgePingResult;
}

export interface OpenOptionsRequest {
  readonly type: 'OPEN_OPTIONS';
}

export type ExtensionRequest = PingWorkerRequest | OpenOptionsRequest;

export interface PongWorkerResponse {
  readonly ok: true;
  readonly type: 'PONG';
  readonly workerReady: true;
  readonly configuredKeyCount: number;
  readonly totalKeyCount: number;
  readonly bridgeStatus: BridgePingResult;
  readonly timestamp: number;
}

export interface OptionsOpenedResponse {
  readonly ok: true;
  readonly type: 'OPTIONS_OPENED';
}

export interface ErrorResponse {
  readonly ok: false;
  readonly error: string;
}

export type ExtensionResponse =
  | PongWorkerResponse
  | OptionsOpenedResponse
  | ErrorResponse;

export function isBridgePingResult(value: unknown): value is BridgePingResult {
  if (typeof value !== 'object' || value === null) {
    return false;
  }
  const candidate = value as Record<string, unknown>;
  return (
    typeof candidate.ok === 'boolean' &&
    typeof candidate.naverMapsAvailable === 'boolean' &&
    (candidate.href === undefined || typeof candidate.href === 'string') &&
    (candidate.error === undefined || typeof candidate.error === 'string')
  );
}

export function isExtensionRequest(value: unknown): value is ExtensionRequest {
  if (typeof value !== 'object' || value === null) {
    return false;
  }
  const candidate = value as Record<string, unknown>;
  if (candidate.type === 'OPEN_OPTIONS') {
    return true;
  }
  if (candidate.type === 'PING') {
    return isBridgePingResult(candidate.bridgeStatus);
  }
  return false;
}

export function getPostMessageTargetOrigin(win: Window): string {
  const origin = win.location?.origin;
  return origin && origin !== 'null' ? origin : '*';
}

export function isBridgeRequest(value: unknown): value is BridgeRequest {
  if (typeof value !== 'object' || value === null) {
    return false;
  }
  const candidate = value as Record<string, unknown>;
  return (
    candidate.channel === BRIDGE_CHANNEL &&
    candidate.direction === 'to-main' &&
    typeof candidate.requestId === 'string' &&
    candidate.type === 'BRIDGE_PING'
  );
}

export function isBridgeResponse(value: unknown): value is BridgeResponse {
  if (typeof value !== 'object' || value === null) {
    return false;
  }
  const candidate = value as Record<string, unknown>;
  return (
    candidate.channel === BRIDGE_CHANNEL &&
    candidate.direction === 'from-main' &&
    typeof candidate.requestId === 'string' &&
    candidate.type === 'BRIDGE_PONG' &&
    candidate.ok === true &&
    typeof candidate.href === 'string' &&
    typeof candidate.naverMapsAvailable === 'boolean'
  );
}
