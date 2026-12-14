import {
  type CommuteConstraint,
  PRIORITIES,
  TRANSPORT_MODES,
} from '../domain/commute';
import type { CommuteOverlayState } from '../geo/isochrone';
import { isRecord } from '../guards';

export const BRIDGE_CHANNEL = 'optihome:main-bridge' as const;

export interface BridgePingResult {
  readonly ok: boolean;
  readonly naverMapsAvailable: boolean;
  readonly href?: string;
  readonly error?: string;
}

export interface BridgeIsochronesResult {
  readonly ok: boolean;
  readonly mapFound: boolean;
  readonly renderedPolygonCount: number;
  readonly error?: string;
}

export const FILTER_NAVIGATION_STRATEGIES = [
  'none',
  'next-router',
  'history-popstate',
] as const;
export type FilterNavigationStrategy = (typeof FILTER_NAVIGATION_STRATEGIES)[number];

export interface BridgeNavigateFilterUrlResult {
  readonly ok: boolean;
  readonly strategy: FilterNavigationStrategy;
  readonly href: string;
  readonly error?: string;
}

export interface BridgePingRequest {
  readonly channel: typeof BRIDGE_CHANNEL;
  readonly direction: 'to-main';
  readonly requestId: string;
  readonly type: 'BRIDGE_PING';
}

export interface BridgeRenderIsochronesRequest {
  readonly channel: typeof BRIDGE_CHANNEL;
  readonly direction: 'to-main';
  readonly requestId: string;
  readonly type: 'BRIDGE_RENDER_ISOCHRONES';
  readonly overlay: CommuteOverlayState;
  readonly fitMap?: boolean;
}

export interface BridgeClearIsochronesRequest {
  readonly channel: typeof BRIDGE_CHANNEL;
  readonly direction: 'to-main';
  readonly requestId: string;
  readonly type: 'BRIDGE_CLEAR_ISOCHRONES';
}

export interface BridgeNavigateFilterUrlRequest {
  readonly channel: typeof BRIDGE_CHANNEL;
  readonly direction: 'to-main';
  readonly requestId: string;
  readonly type: 'BRIDGE_NAVIGATE_FILTER_URL';
  readonly url: string;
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

export interface BridgeIsochronesResponse {
  readonly channel: typeof BRIDGE_CHANNEL;
  readonly direction: 'from-main';
  readonly requestId: string;
  readonly type: 'BRIDGE_ISOCHRONES_RESULT';
  readonly ok: boolean;
  readonly mapFound: boolean;
  readonly renderedPolygonCount: number;
  readonly error?: string;
}

export interface BridgeNavigateFilterUrlResponse {
  readonly channel: typeof BRIDGE_CHANNEL;
  readonly direction: 'from-main';
  readonly requestId: string;
  readonly type: 'BRIDGE_NAVIGATE_FILTER_URL_RESULT';
  readonly ok: boolean;
  readonly strategy: FilterNavigationStrategy;
  readonly href: string;
  readonly error?: string;
}

export type BridgeRequest =
  | BridgePingRequest
  | BridgeRenderIsochronesRequest
  | BridgeClearIsochronesRequest
  | BridgeNavigateFilterUrlRequest;

export type BridgeResponse =
  | BridgePongResponse
  | BridgeIsochronesResponse
  | BridgeNavigateFilterUrlResponse;

export interface PingWorkerRequest {
  readonly type: 'PING';
  readonly bridgeStatus: BridgePingResult;
}

export interface OpenOptionsRequest {
  readonly type: 'OPEN_OPTIONS';
}

export interface ComputeCommuteOverlayRequest {
  readonly type: 'COMPUTE_COMMUTE_OVERLAY';
  readonly constraints: readonly CommuteConstraint[];
}

export type ExtensionRequest =
  | PingWorkerRequest
  | OpenOptionsRequest
  | ComputeCommuteOverlayRequest;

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

export interface CommuteOverlayResponse {
  readonly ok: true;
  readonly type: 'COMMUTE_OVERLAY_RESULT';
  readonly overlay: CommuteOverlayState;
}

export interface ErrorResponse {
  readonly ok: false;
  readonly error: string;
}

export type ExtensionResponse =
  | PongWorkerResponse
  | OptionsOpenedResponse
  | CommuteOverlayResponse
  | ErrorResponse;

function isIsochroneGeometryLike(value: unknown): boolean {
  if (!isRecord(value)) {
    return false;
  }
  return (
    (value.type === 'Polygon' || value.type === 'MultiPolygon') &&
    Array.isArray(value.coordinates)
  );
}

function isGeoBoundsLike(value: unknown): boolean {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.south === 'number' &&
    typeof value.west === 'number' &&
    typeof value.north === 'number' &&
    typeof value.east === 'number'
  );
}

export function isCommuteOverlayState(value: unknown): value is CommuteOverlayState {
  if (!isRecord(value)) {
    return false;
  }
  if (value.requiredZone !== null && !isIsochroneGeometryLike(value.requiredZone)) {
    return false;
  }
  if (typeof value.requiredIntersectionEmpty !== 'boolean') {
    return false;
  }
  if (
    !Array.isArray(value.preferredOverlays) ||
    !value.preferredOverlays.every(
      (item) => isRecord(item) && isIsochroneGeometryLike(item.geometry),
    )
  ) {
    return false;
  }
  if (value.fitBounds !== null && !isGeoBoundsLike(value.fitBounds)) {
    return false;
  }
  return true;
}

export function isCommuteConstraint(value: unknown): value is CommuteConstraint {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.label === 'string' &&
    typeof value.maxTravelMinutes === 'number' &&
    Number.isFinite(value.maxTravelMinutes) &&
    typeof value.priority === 'string' &&
    (PRIORITIES as readonly string[]).includes(value.priority) &&
    typeof value.transportMode === 'string' &&
    (TRANSPORT_MODES as readonly string[]).includes(value.transportMode)
  );
}

export function isBridgePingResult(value: unknown): value is BridgePingResult {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.ok === 'boolean' &&
    typeof value.naverMapsAvailable === 'boolean' &&
    (value.href === undefined || typeof value.href === 'string') &&
    (value.error === undefined || typeof value.error === 'string')
  );
}

export function isExtensionRequest(value: unknown): value is ExtensionRequest {
  if (!isRecord(value)) {
    return false;
  }
  if (value.type === 'OPEN_OPTIONS') {
    return true;
  }
  if (value.type === 'PING') {
    return isBridgePingResult(value.bridgeStatus);
  }
  if (value.type === 'COMPUTE_COMMUTE_OVERLAY') {
    return (
      Array.isArray(value.constraints) &&
      value.constraints.every((item) => isCommuteConstraint(item))
    );
  }
  return false;
}

export function getPostMessageTargetOrigin(win: Window): string {
  const origin = win.location?.origin;
  return origin && origin !== 'null' ? origin : '*';
}

export function isBridgeRequest(value: unknown): value is BridgeRequest {
  if (!isRecord(value)) {
    return false;
  }
  if (
    value.channel !== BRIDGE_CHANNEL ||
    value.direction !== 'to-main' ||
    typeof value.requestId !== 'string'
  ) {
    return false;
  }
  if (value.type === 'BRIDGE_PING' || value.type === 'BRIDGE_CLEAR_ISOCHRONES') {
    return true;
  }
  if (value.type === 'BRIDGE_RENDER_ISOCHRONES') {
    return isCommuteOverlayState(value.overlay);
  }
  if (value.type === 'BRIDGE_NAVIGATE_FILTER_URL') {
    return typeof value.url === 'string' && value.url.length > 0;
  }
  return false;
}

export function isBridgeResponse(value: unknown): value is BridgeResponse {
  if (!isRecord(value)) {
    return false;
  }
  if (
    value.channel !== BRIDGE_CHANNEL ||
    value.direction !== 'from-main' ||
    typeof value.requestId !== 'string'
  ) {
    return false;
  }
  if (value.type === 'BRIDGE_PONG') {
    return (
      value.ok === true &&
      typeof value.href === 'string' &&
      typeof value.naverMapsAvailable === 'boolean'
    );
  }
  if (value.type === 'BRIDGE_ISOCHRONES_RESULT') {
    return (
      typeof value.ok === 'boolean' &&
      typeof value.mapFound === 'boolean' &&
      typeof value.renderedPolygonCount === 'number' &&
      (value.error === undefined || typeof value.error === 'string')
    );
  }
  if (value.type === 'BRIDGE_NAVIGATE_FILTER_URL_RESULT') {
    return (
      typeof value.ok === 'boolean' &&
      typeof value.strategy === 'string' &&
      (FILTER_NAVIGATION_STRATEGIES as readonly string[]).includes(value.strategy) &&
      typeof value.href === 'string' &&
      (value.error === undefined || typeof value.error === 'string')
    );
  }
  return false;
}
