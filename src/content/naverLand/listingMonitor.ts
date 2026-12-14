import {
  emptyCommuteOverlayState,
  type CommuteOverlayState,
} from '../../shared/geo/isochrone';
import {
  evaluateListingRecord,
  evaluateListings,
  type EvaluatedListing,
} from '../../shared/naverLand/listingEvaluator';
import {
  upsertInterceptedListingRecords,
  type InterceptedListingRecord,
} from '../../shared/naverLand/listingPayload';
import { SHADOW_HOST_ID } from '../shadowHost';
import {
  findListingElements,
  parseListingFromDomElement,
} from './domListingParser';
import {
  BADGE_ROW_ATTR,
  BADGE_ROW_SELECTOR,
  decorateListingElement,
  LISTING_STYLE_ELEMENT_ID,
} from './listingBadgeDecorator';

const SHADOW_HOST_SELECTOR = `#${SHADOW_HOST_ID}`;

export interface ListingMonitorOptions {
  readonly doc: Document;
  readonly initialHideTraps?: boolean;
  readonly initialOverlay?: CommuteOverlayState;
}

export interface ListingMonitor {
  start(): void;
  stop(): void;
  ingestRecords(records: readonly InterceptedListingRecord[]): void;
  setCommuteOverlay(overlay: CommuteOverlayState): void;
  setHideTraps(hideTraps: boolean): void;
  refresh(): void;
  getEvaluations(): ReadonlyMap<string, EvaluatedListing>;
}

const MAX_STORED_RECORDS = 3000;

function isInternalMutationNode(node: Node): boolean {
  if (!(node instanceof Element)) {
    return false;
  }
  return (
    node.id === LISTING_STYLE_ELEMENT_ID ||
    node.id === SHADOW_HOST_ID ||
    node.hasAttribute(BADGE_ROW_ATTR) ||
    Boolean(node.closest(BADGE_ROW_SELECTOR)) ||
    Boolean(node.closest(SHADOW_HOST_SELECTOR))
  );
}

function shouldIgnoreMutations(mutations: readonly MutationRecord[]): boolean {
  for (const mutation of mutations) {
    if (mutation.type !== 'childList') {
      continue;
    }
    const targetIsInternal = isInternalMutationNode(mutation.target);
    if (targetIsInternal) {
      continue;
    }
    for (const node of mutation.addedNodes) {
      if (!isInternalMutationNode(node)) {
        return false;
      }
    }
    for (const node of mutation.removedNodes) {
      if (!isInternalMutationNode(node)) {
        return false;
      }
    }
  }
  return true;
}

/**
 * Maintains the live store of passively intercepted `fin.land.naver.com`
 * listings, evaluates traps (with same-complex `peerMedianEffective240`) and
 * Turf.js commute reachability, falls back to DOM text parsing when needed,
 * injects inline warning badges, and dims/hides flagged cards reactively via
 * `MutationObserver`.
 */
export function createListingMonitor(
  options: ListingMonitorOptions,
): ListingMonitor {
  const { doc } = options;
  const recordsById = new Map<string, InterceptedListingRecord>();
  let evaluations = new Map<string, EvaluatedListing>();
  let overlay: CommuteOverlayState =
    options.initialOverlay ?? emptyCommuteOverlayState();
  let hideTraps = options.initialHideTraps ?? false;
  let observer: MutationObserver | null = null;
  let scheduled = false;
  let started = false;

  function recomputeEvaluations(): void {
    evaluations = evaluateListings(Array.from(recordsById.values()), overlay);
  }

  function hasNewDomSignals(
    existing: InterceptedListingRecord | undefined,
    incoming: InterceptedListingRecord,
  ): boolean {
    if (!existing) {
      return true;
    }
    if (existing.floorKind === 'standard' && incoming.floorKind !== 'standard') {
      return true;
    }
    if (existing.maintenanceFeeManwon === null && incoming.maintenanceFeeManwon !== null) {
      return true;
    }
    if (!existing.hasShortTermKeyword && incoming.hasShortTermKeyword) {
      return true;
    }
    if (!existing.hasPartialUnitKeyword && incoming.hasPartialUnitKeyword) {
      return true;
    }
    return false;
  }

  function applyToDom(): void {
    const matched = findListingElements(doc);
    const pendingDomEnrichments: InterceptedListingRecord[] = [];
    const deferredMarkers: Array<{ element: HTMLElement; articleId: string | null }> = [];

    for (const { element, articleId, viewKind } of matched) {
      if (viewKind === 'marker') {
        deferredMarkers.push({ element, articleId });
        continue;
      }

      let evaluation = articleId ? evaluations.get(articleId) : undefined;
      const existingRecord = articleId ? recordsById.get(articleId) : undefined;
      const domRecord = parseListingFromDomElement(element, articleId);

      if (domRecord && articleId && hasNewDomSignals(existingRecord, domRecord)) {
        pendingDomEnrichments.push(domRecord);
        upsertInterceptedListingRecords(recordsById, [domRecord], MAX_STORED_RECORDS);
        const mergedRecord = recordsById.get(articleId) ?? domRecord;
        evaluation = evaluateListingRecord(
          mergedRecord,
          overlay,
          evaluation?.listing.peerMedianEffective240 ?? null,
        );
        evaluations.set(articleId, evaluation);
      } else if (!evaluation && domRecord) {
        evaluation = evaluateListingRecord(domRecord, overlay, null);
      }

      if (!evaluation) {
        continue;
      }

      decorateListingElement(element, evaluation, {
        hideTraps,
        viewKind,
      });
    }

    if (pendingDomEnrichments.length > 0) {
      recomputeEvaluations();
    }

    for (const { element, articleId } of deferredMarkers) {
      const evaluation = articleId ? evaluations.get(articleId) : undefined;
      if (!evaluation) {
        continue;
      }
      decorateListingElement(element, evaluation, {
        hideTraps,
        viewKind: 'marker',
      });
    }
  }

  function scheduleRefresh(): void {
    if (scheduled) {
      return;
    }
    scheduled = true;
    queueMicrotask(() => {
      scheduled = false;
      if (!started) {
        return;
      }
      applyToDom();
    });
  }

  return {
    start(): void {
      if (started) {
        return;
      }
      started = true;
      recomputeEvaluations();
      applyToDom();

      const root = doc.body ?? doc.documentElement;
      if (root && typeof MutationObserver !== 'undefined') {
        observer = new MutationObserver((mutations) => {
          if (shouldIgnoreMutations(mutations)) {
            return;
          }
          scheduleRefresh();
        });
        observer.observe(root, {
          childList: true,
          subtree: true,
        });
      }
    },

    stop(): void {
      started = false;
      observer?.disconnect();
      observer = null;
    },

    ingestRecords(records: readonly InterceptedListingRecord[]): void {
      if (records.length === 0) {
        return;
      }
      upsertInterceptedListingRecords(recordsById, records, MAX_STORED_RECORDS);

      recomputeEvaluations();
      if (started) {
        applyToDom();
      }
    },

    setCommuteOverlay(nextOverlay: CommuteOverlayState): void {
      overlay = nextOverlay;
      recomputeEvaluations();
      if (started) {
        applyToDom();
      }
    },

    setHideTraps(nextHideTraps: boolean): void {
      hideTraps = nextHideTraps;
      if (started) {
        applyToDom();
      }
    },

    refresh(): void {
      recomputeEvaluations();
      applyToDom();
    },

    getEvaluations(): ReadonlyMap<string, EvaluatedListing> {
      return evaluations;
    },
  };
}
