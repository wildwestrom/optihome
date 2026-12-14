import type { CommuteConstraint } from '../shared/domain/commute';
import type { SearchCriteria } from '../shared/domain/criteria';
import {
  type CommuteOverlayState,
  emptyCommuteOverlayState,
} from '../shared/geo/isochrone';
import type { BridgeClient } from '../shared/messaging/bridgeClient';
import type {
  BridgeIsochronesResult,
  ExtensionRequest,
  ExtensionResponse,
  PongWorkerResponse,
} from '../shared/messaging/protocol';
import {
  type ApplyFilterResult,
  type NaverLandFilterController,
} from './naverLand/filterController';

export interface ContentCoordinatorDeps {
  readonly bridgeClient: BridgeClient;
  readonly sendToBackground: (message: ExtensionRequest) => Promise<ExtensionResponse>;
  readonly filterController: NaverLandFilterController;
}

export interface CommuteOverlayApplyResult {
  readonly overlay: CommuteOverlayState;
  readonly bridgeResult: BridgeIsochronesResult;
}

export interface ContentCoordinator {
  checkConnection(): Promise<PongWorkerResponse>;
  openSettings(): Promise<void>;
  syncCriteriaFromUrl(existing?: SearchCriteria): SearchCriteria;
  applySearchCriteria(criteria: SearchCriteria): Promise<ApplyFilterResult>;
  applyCommuteConstraints(
    constraints: readonly CommuteConstraint[],
  ): Promise<CommuteOverlayApplyResult>;
  clearCommuteOverlay(): Promise<BridgeIsochronesResult>;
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

    syncCriteriaFromUrl(existing?: SearchCriteria): SearchCriteria {
      return deps.filterController.readCriteriaFromUrl(existing);
    },

    async applySearchCriteria(criteria: SearchCriteria): Promise<ApplyFilterResult> {
      return deps.filterController.applyCriteria(criteria);
    },

    async applyCommuteConstraints(
      constraints: readonly CommuteConstraint[],
    ): Promise<CommuteOverlayApplyResult> {
      if (constraints.length === 0) {
        const bridgeResult = await deps.bridgeClient.clearIsochrones();
        return {
          overlay: emptyCommuteOverlayState(),
          bridgeResult,
        };
      }

      const response = await deps.sendToBackground({
        type: 'COMPUTE_COMMUTE_OVERLAY',
        constraints,
      });
      if (!response.ok || response.type !== 'COMMUTE_OVERLAY_RESULT') {
        throw new Error(response.ok ? 'Unexpected worker response' : response.error);
      }

      const { overlay } = response;
      const hasRenderablePolygons =
        overlay.requiredZone !== null || overlay.preferredOverlays.length > 0;

      const bridgeResult = hasRenderablePolygons
        ? await deps.bridgeClient.renderIsochrones(overlay, { fitMap: true })
        : await deps.bridgeClient.clearIsochrones();

      return {
        overlay,
        bridgeResult,
      };
    },

    async clearCommuteOverlay(): Promise<BridgeIsochronesResult> {
      return deps.bridgeClient.clearIsochrones();
    },
  };
}
