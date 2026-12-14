import type { ChatHistoryEntry } from '../shared/chat/types';
import { buildViewportSnapshot } from '../shared/chat/viewportSnapshot';
import type { CommuteConstraint } from '../shared/domain/commute';
import {
  type CriteriaPatch,
  type SearchCriteria,
  applyCriteriaPatch,
} from '../shared/domain/criteria';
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
import type { ListingMonitor } from './naverLand/listingMonitor';

export interface ContentCoordinatorDeps {
  readonly bridgeClient: BridgeClient;
  readonly sendToBackground: (message: ExtensionRequest) => Promise<ExtensionResponse>;
  readonly filterController: NaverLandFilterController;
  readonly listingMonitor?: ListingMonitor;
}

export interface CommuteOverlayApplyResult {
  readonly overlay: CommuteOverlayState;
  readonly bridgeResult: BridgeIsochronesResult;
}

export interface ChatTurnParams {
  readonly userMessage: string;
  readonly history: readonly ChatHistoryEntry[];
  readonly currentCriteria: SearchCriteria;
}

export interface CriteriaChangeResult {
  readonly syncedCriteria: SearchCriteria;
  readonly nextCriteria: SearchCriteria;
  readonly filterResult: ApplyFilterResult;
  readonly commuteResult: CommuteOverlayApplyResult | null;
  readonly commuteError: string | null;
}

export interface ChatTurnExecutionResult extends CriteriaChangeResult {
  readonly reply: string;
  readonly patch: CriteriaPatch;
}

export interface ContentCoordinator {
  checkConnection(): Promise<PongWorkerResponse>;
  openSettings(): Promise<void>;
  syncCriteriaFromUrl(existing?: SearchCriteria): SearchCriteria;
  applySearchCriteria(criteria: SearchCriteria): Promise<ApplyFilterResult>;
  setHideTraps(hideTraps: boolean): void;
  applyCommuteConstraints(
    constraints: readonly CommuteConstraint[],
  ): Promise<CommuteOverlayApplyResult>;
  clearCommuteOverlay(): Promise<BridgeIsochronesResult>;
  runChatTurn(params: ChatTurnParams): Promise<ChatTurnExecutionResult>;
  applyCriteriaChange(
    patch: CriteriaPatch,
    currentCriteria: SearchCriteria,
  ): Promise<CriteriaChangeResult>;
}

function areCommutesEqual(
  a: readonly CommuteConstraint[],
  b: readonly CommuteConstraint[],
): boolean {
  if (a.length !== b.length) {
    return false;
  }
  return a.every((item, index) => {
    const other = b[index];
    return (
      other !== undefined &&
      item.label === other.label &&
      item.maxTravelMinutes === other.maxTravelMinutes &&
      item.priority === other.priority &&
      item.transportMode === other.transportMode
    );
  });
}

export function createContentCoordinator(deps: ContentCoordinatorDeps): ContentCoordinator {
  let lastRequiredIntersectionEmpty = false;

  const coordinator: ContentCoordinator = {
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
      deps.listingMonitor?.setHideTraps(criteria.hideTraps);
      return deps.filterController.applyCriteria(criteria);
    },

    setHideTraps(hideTraps: boolean): void {
      deps.listingMonitor?.setHideTraps(hideTraps);
    },

    async applyCommuteConstraints(
      constraints: readonly CommuteConstraint[],
    ): Promise<CommuteOverlayApplyResult> {
      if (constraints.length === 0) {
        const emptyOverlay = emptyCommuteOverlayState();
        lastRequiredIntersectionEmpty = false;
        deps.listingMonitor?.setCommuteOverlay(emptyOverlay);
        const bridgeResult = await deps.bridgeClient.clearIsochrones();
        return {
          overlay: emptyOverlay,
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
      lastRequiredIntersectionEmpty = overlay.requiredIntersectionEmpty;
      deps.listingMonitor?.setCommuteOverlay(overlay);
      const hasRenderablePolygons =
        overlay.requiredZone !== null ||
        (overlay.requiredOverlays?.length ?? 0) > 0 ||
        overlay.preferredOverlays.length > 0;

      const bridgeResult = hasRenderablePolygons
        ? await deps.bridgeClient.renderIsochrones(overlay, { fitMap: true })
        : await deps.bridgeClient.clearIsochrones();

      return {
        overlay,
        bridgeResult,
      };
    },

    async clearCommuteOverlay(): Promise<BridgeIsochronesResult> {
      lastRequiredIntersectionEmpty = false;
      deps.listingMonitor?.setCommuteOverlay(emptyCommuteOverlayState());
      return deps.bridgeClient.clearIsochrones();
    },

    async applyCriteriaChange(
      patch: CriteriaPatch,
      currentCriteria: SearchCriteria,
    ): Promise<CriteriaChangeResult> {
      const syncedCriteria = coordinator.syncCriteriaFromUrl(currentCriteria);
      return applySyncedPatch(patch, syncedCriteria);
    },

    async runChatTurn(params: ChatTurnParams): Promise<ChatTurnExecutionResult> {
      const syncedCriteria = coordinator.syncCriteriaFromUrl(params.currentCriteria);
      const viewportSnapshot = deps.listingMonitor
        ? buildViewportSnapshot(deps.listingMonitor.getEvaluations().values(), {
            requiredIntersectionEmpty: lastRequiredIntersectionEmpty,
          })
        : undefined;
      const response = await deps.sendToBackground({
        type: 'CHAT_TURN',
        userMessage: params.userMessage,
        history: params.history,
        currentCriteria: syncedCriteria,
        ...(viewportSnapshot !== undefined ? { viewportSnapshot } : {}),
      });
      if (!response.ok || response.type !== 'CHAT_TURN_RESULT') {
        throw new Error(response.ok ? 'Unexpected worker response' : response.error);
      }

      const applied = await applySyncedPatch(response.patch, syncedCriteria);
      return {
        reply: response.reply,
        patch: response.patch,
        ...applied,
      };
    },
  };

  async function applySyncedPatch(
    patch: CriteriaPatch,
    syncedCriteria: SearchCriteria,
  ): Promise<CriteriaChangeResult> {
    const patchedCriteria = applyCriteriaPatch(patch, syncedCriteria);
    const filterResult = await coordinator.applySearchCriteria(patchedCriteria);

    let nextCriteria = patchedCriteria;
    let commuteResult: CommuteOverlayApplyResult | null = null;
    let commuteError: string | null = null;

    if (!areCommutesEqual(syncedCriteria.commutes, patchedCriteria.commutes)) {
      try {
        commuteResult = await coordinator.applyCommuteConstraints(patchedCriteria.commutes);
      } catch (err) {
        commuteError = err instanceof Error ? err.message : String(err);
        // Keep previously applied commutes so we don't show a chip for an undrawn
        // overlay or block retrying the same commute once API keys are configured.
        nextCriteria = {
          ...patchedCriteria,
          commutes: syncedCriteria.commutes,
        };
      }
    }

    deps.listingMonitor?.refresh();

    return {
      syncedCriteria,
      nextCriteria,
      filterResult,
      commuteResult,
      commuteError,
    };
  }

  return coordinator;
}
