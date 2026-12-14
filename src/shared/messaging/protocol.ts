import type { ChatHistoryEntry } from '../chat/types';
import type { ViewportSnapshot } from '../chat/viewportSnapshot';
import {
  type CommuteConstraint,
  PRIORITIES,
  TRANSPORT_MODES,
} from '../domain/commute';
import type { CriteriaPatch, SearchCriteria } from '../domain/criteria';
import { DEALS, HOUSING_TYPES, type Deal, type HousingType } from '../domain/housing';
import { FLOOR_KINDS, type FloorKind } from '../domain/trap';
import type { CommuteOverlayState } from '../geo/isochrone';
import { isRecord } from '../guards';
import type { InterceptedListingRecord } from '../naverLand/listingPayload';
import type { TrapClassificationNeeds } from '../naverLand/listingSignals';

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

export interface BridgeChatPanelLeftEdgeResult {
  readonly mapFound: boolean;
  readonly refreshed: boolean;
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

export interface BridgeSyncListingsRequest {
  readonly channel: typeof BRIDGE_CHANNEL;
  readonly direction: 'to-main';
  readonly requestId: string;
  readonly type: 'BRIDGE_SYNC_LISTINGS';
}

export interface BridgeSetChatPanelLeftEdgeRequest {
  readonly channel: typeof BRIDGE_CHANNEL;
  readonly direction: 'to-main';
  readonly requestId: string;
  readonly type: 'BRIDGE_SET_CHAT_PANEL_LEFT_EDGE';
  readonly panelLeftPx: number | null;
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

export interface BridgeListingsResultResponse {
  readonly channel: typeof BRIDGE_CHANNEL;
  readonly direction: 'from-main';
  readonly requestId: string;
  readonly type: 'BRIDGE_LISTINGS_RESULT';
  readonly ok: true;
  readonly records: readonly InterceptedListingRecord[];
}

export interface BridgeChatPanelLeftEdgeResponse {
  readonly channel: typeof BRIDGE_CHANNEL;
  readonly direction: 'from-main';
  readonly requestId: string;
  readonly type: 'BRIDGE_CHAT_PANEL_LEFT_EDGE_RESULT';
  readonly mapFound: boolean;
  readonly refreshed: boolean;
}

export interface BridgeListingBatchEvent {
  readonly channel: typeof BRIDGE_CHANNEL;
  readonly direction: 'from-main';
  readonly type: 'BRIDGE_LISTING_BATCH';
  readonly records: readonly InterceptedListingRecord[];
}

export type BridgeRequest =
  | BridgePingRequest
  | BridgeRenderIsochronesRequest
  | BridgeClearIsochronesRequest
  | BridgeNavigateFilterUrlRequest
  | BridgeSyncListingsRequest
  | BridgeSetChatPanelLeftEdgeRequest;

export type BridgeResponse =
  | BridgePongResponse
  | BridgeIsochronesResponse
  | BridgeNavigateFilterUrlResponse
  | BridgeListingsResultResponse
  | BridgeChatPanelLeftEdgeResponse;

export type BridgeEvent = BridgeListingBatchEvent;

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

export interface ChatTurnRequest {
  readonly type: 'CHAT_TURN';
  readonly userMessage: string;
  readonly history: readonly ChatHistoryEntry[];
  readonly currentCriteria: SearchCriteria;
  readonly viewportSnapshot?: ViewportSnapshot;
}

export interface TrapClassificationItemPayload {
  readonly articleId: string;
  readonly housingType: HousingType;
  readonly deal: Deal;
  readonly floorInfo: string | null;
  readonly title: string | null;
  readonly rawDescription: string;
  readonly needs: TrapClassificationNeeds;
}

export interface TrapClassificationOutcomePayload {
  readonly articleId: string;
  readonly floorKind?: FloorKind;
  readonly isShortTerm?: boolean;
  readonly isPartialUnit?: boolean;
}

export interface ClassifyListingTrapsRequest {
  readonly type: 'CLASSIFY_LISTING_TRAPS';
  readonly items: readonly TrapClassificationItemPayload[];
}

export type ExtensionRequest =
  | PingWorkerRequest
  | OpenOptionsRequest
  | ComputeCommuteOverlayRequest
  | ChatTurnRequest
  | ClassifyListingTrapsRequest;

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

export interface ChatTurnResponse {
  readonly ok: true;
  readonly type: 'CHAT_TURN_RESULT';
  readonly reply: string;
  readonly patch: CriteriaPatch;
}

export interface ClassifyListingTrapsResponse {
  readonly ok: true;
  readonly type: 'CLASSIFY_LISTING_TRAPS_RESULT';
  readonly outcomes: readonly TrapClassificationOutcomePayload[];
}

export interface ErrorResponse {
  readonly ok: false;
  readonly error: string;
}

export type ExtensionResponse =
  | PongWorkerResponse
  | OptionsOpenedResponse
  | CommuteOverlayResponse
  | ChatTurnResponse
  | ClassifyListingTrapsResponse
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

function isCommuteOverlayLayerArray(value: unknown): boolean {
  return (
    Array.isArray(value) &&
    value.every((item) => isRecord(item) && isIsochroneGeometryLike(item.geometry))
  );
}

export function isCommuteOverlayState(value: unknown): value is CommuteOverlayState {
  if (!isRecord(value)) {
    return false;
  }
  if (value.requiredZone !== null && !isIsochroneGeometryLike(value.requiredZone)) {
    return false;
  }
  if (
    value.requiredOverlays !== undefined &&
    !isCommuteOverlayLayerArray(value.requiredOverlays)
  ) {
    return false;
  }
  if (typeof value.requiredIntersectionEmpty !== 'boolean') {
    return false;
  }
  if (!isCommuteOverlayLayerArray(value.preferredOverlays)) {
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

function isChatHistoryEntry(value: unknown): value is ChatHistoryEntry {
  if (!isRecord(value)) {
    return false;
  }
  return (
    (value.role === 'user' || value.role === 'assistant') &&
    typeof value.content === 'string'
  );
}

function isSearchCriteriaLike(value: unknown): value is SearchCriteria {
  if (!isRecord(value)) {
    return false;
  }
  if (
    !Array.isArray(value.housingTypes) ||
    !value.housingTypes.every(
      (item) => typeof item === 'string' && (HOUSING_TYPES as readonly string[]).includes(item),
    )
  ) {
    return false;
  }
  if (
    !Array.isArray(value.deals) ||
    !value.deals.every(
      (item) => typeof item === 'string' && (DEALS as readonly string[]).includes(item),
    )
  ) {
    return false;
  }
  if (!isRecord(value.budget)) {
    return false;
  }
  if (
    !isNullableFiniteNumber(value.budget.maxSale) ||
    !isNullableFiniteNumber(value.budget.maxDeposit) ||
    !isNullableFiniteNumber(value.budget.maxMonthlyRent)
  ) {
    return false;
  }
  if (
    !isNullableFiniteNumber(value.minFloorSpace) ||
    !isNullableFiniteNumber(value.maxFloorSpace)
  ) {
    return false;
  }
  if (
    !Array.isArray(value.commutes) ||
    !value.commutes.every((item) => isCommuteConstraint(item))
  ) {
    return false;
  }
  return typeof value.hideTraps === 'boolean';
}

function isTrapClassificationItemLike(value: unknown): value is TrapClassificationItemPayload {
  if (!isRecord(value)) {
    return false;
  }
  if (
    typeof value.articleId !== 'string' ||
    value.articleId.length === 0 ||
    typeof value.housingType !== 'string' ||
    !(HOUSING_TYPES as readonly string[]).includes(value.housingType) ||
    typeof value.deal !== 'string' ||
    !(DEALS as readonly string[]).includes(value.deal) ||
    !(value.floorInfo === null || typeof value.floorInfo === 'string') ||
    !(value.title === null || typeof value.title === 'string') ||
    typeof value.rawDescription !== 'string' ||
    !isRecord(value.needs)
  ) {
    return false;
  }
  return (
    typeof value.needs.floorKind === 'boolean' &&
    typeof value.needs.shortTerm === 'boolean' &&
    typeof value.needs.partialUnit === 'boolean'
  );
}

function isViewportSnapshotLike(value: unknown): value is ViewportSnapshot {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.totalListings === 'number' &&
    Number.isFinite(value.totalListings) &&
    typeof value.flaggedCount === 'number' &&
    Number.isFinite(value.flaggedCount) &&
    typeof value.requiredIntersectionEmpty === 'boolean' &&
    isRecord(value.reachability) &&
    isRecord(value.trapCounts) &&
    isRecord(value.cleanStats) &&
    Array.isArray(value.sampleListings)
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
  if (value.type === 'CHAT_TURN') {
    return (
      typeof value.userMessage === 'string' &&
      value.userMessage.trim().length > 0 &&
      Array.isArray(value.history) &&
      value.history.every((item) => isChatHistoryEntry(item)) &&
      isSearchCriteriaLike(value.currentCriteria) &&
      (value.viewportSnapshot === undefined ||
        isViewportSnapshotLike(value.viewportSnapshot))
    );
  }
  if (value.type === 'CLASSIFY_LISTING_TRAPS') {
    return (
      Array.isArray(value.items) &&
      value.items.every((item) => isTrapClassificationItemLike(item))
    );
  }
  return false;
}

export function getPostMessageTargetOrigin(win: Window): string {
  const origin = win.location?.origin;
  return origin && origin !== 'null' ? origin : '*';
}

function isGeoPointLike(value: unknown): boolean {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.lat === 'number' &&
    Number.isFinite(value.lat) &&
    typeof value.lng === 'number' &&
    Number.isFinite(value.lng)
  );
}

function isNullableString(value: unknown): boolean {
  return value === null || typeof value === 'string';
}

function isNullableFiniteNumber(value: unknown): boolean {
  return value === null || (typeof value === 'number' && Number.isFinite(value));
}

export function isInterceptedListingRecord(
  value: unknown,
): value is InterceptedListingRecord {
  if (!isRecord(value)) {
    return false;
  }
  if (typeof value.articleId !== 'string' || value.articleId.length === 0) {
    return false;
  }
  if (
    !isNullableString(value.complexId) ||
    !isNullableString(value.complexName) ||
    !isNullableString(value.title) ||
    !isNullableString(value.floorInfo) ||
    !isNullableFiniteNumber(value.maintenanceFeeManwon)
  ) {
    return false;
  }
  if (value.coordinates !== null && !isGeoPointLike(value.coordinates)) {
    return false;
  }
  if (typeof value.rawDescription !== 'string') {
    return false;
  }
  if (value.source !== 'fetch' && value.source !== 'dom') {
    return false;
  }
  if (!isRecord(value.listing)) {
    return false;
  }
  const listing = value.listing;
  if (
    typeof listing.housingType !== 'string' ||
    !(HOUSING_TYPES as readonly string[]).includes(listing.housingType) ||
    typeof listing.deal !== 'string' ||
    !(DEALS as readonly string[]).includes(listing.deal) ||
    typeof listing.amountManwon !== 'number' ||
    !Number.isFinite(listing.amountManwon) ||
    typeof listing.monthlyRentManwon !== 'number' ||
    !Number.isFinite(listing.monthlyRentManwon) ||
    !isNullableFiniteNumber(listing.floorSpace) ||
    typeof listing.locationId !== 'number' ||
    !Number.isFinite(listing.locationId)
  ) {
    return false;
  }
  if (
    typeof value.floorKind !== 'string' ||
    !(FLOOR_KINDS as readonly string[]).includes(value.floorKind)
  ) {
    return false;
  }
  if (
    typeof value.hasShortTermKeyword !== 'boolean' ||
    typeof value.hasPartialUnitKeyword !== 'boolean'
  ) {
    return false;
  }
  return true;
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
  if (
    value.type === 'BRIDGE_PING' ||
    value.type === 'BRIDGE_CLEAR_ISOCHRONES' ||
    value.type === 'BRIDGE_SYNC_LISTINGS'
  ) {
    return true;
  }
  if (value.type === 'BRIDGE_RENDER_ISOCHRONES') {
    return isCommuteOverlayState(value.overlay);
  }
  if (value.type === 'BRIDGE_NAVIGATE_FILTER_URL') {
    return typeof value.url === 'string' && value.url.length > 0;
  }
  if (value.type === 'BRIDGE_SET_CHAT_PANEL_LEFT_EDGE') {
    return isNullableFiniteNumber(value.panelLeftPx);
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
  if (value.type === 'BRIDGE_LISTINGS_RESULT') {
    return (
      value.ok === true &&
      Array.isArray(value.records) &&
      value.records.every((item) => isInterceptedListingRecord(item))
    );
  }
  if (value.type === 'BRIDGE_CHAT_PANEL_LEFT_EDGE_RESULT') {
    return (
      typeof value.mapFound === 'boolean' &&
      typeof value.refreshed === 'boolean'
    );
  }
  return false;
}

export function isBridgeEvent(value: unknown): value is BridgeEvent {
  if (!isRecord(value)) {
    return false;
  }
  if (value.channel !== BRIDGE_CHANNEL || value.direction !== 'from-main') {
    return false;
  }
  if (value.type === 'BRIDGE_LISTING_BATCH') {
    return (
      Array.isArray(value.records) &&
      value.records.every((item) => isInterceptedListingRecord(item))
    );
  }
  return false;
}
