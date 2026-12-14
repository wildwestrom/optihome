import type { BridgeViewportOcclusionResult } from '../shared/messaging/protocol';
import {
  type LocatedNaverMainMap,
  type NaverBoundsPosition,
  type NaverMainMapLike,
  type NaverWindow,
  findNaverMainMap,
} from './naverMapLocator';

export interface HorizontalMapRect {
  readonly left: number;
  readonly right: number;
  readonly width: number;
}

export interface EffectiveRightOcclusionInput {
  readonly mapRect: HorizontalMapRect;
  readonly viewportWidth: number;
  readonly panelLeftPx: number | null;
  readonly gapPx?: number;
  readonly baseMarginPx?: number;
}

export interface EffectiveRightOcclusion {
  readonly rightInsetPx: number;
  readonly visibleWidthFraction: number;
  readonly fitBoundsRightMarginPx: number;
}

export interface FitBoundsMargin {
  readonly top: number;
  readonly right: number;
  readonly bottom: number;
  readonly left: number;
}

export interface NaverMapViewportController {
  setChatPanelOcclusion(panelLeftPx: number | null): BridgeViewportOcclusionResult;
  getFitBoundsMargin(baseMarginPx?: number): FitBoundsMargin;
  ensureAttached(): boolean;
  uninstall(): void;
}

const DEFAULT_GAP_PX = 12;
const DEFAULT_BASE_MARGIN_PX = 48;
const MIN_UNOBSTRUCTED_PX = 240;
const MIN_UNOBSTRUCTED_RATIO = 0.35;
const MIN_FIT_BOUNDS_INNER_WIDTH_PX = 160;

function noOcclusion(baseMarginPx: number): EffectiveRightOcclusion {
  return {
    rightInsetPx: 0,
    visibleWidthFraction: 1,
    fitBoundsRightMarginPx: baseMarginPx,
  };
}

/**
 * Computes how much of the right side of `#main_map` is occluded by an open
 * OptiHome chat panel (plus any `#main_map` overflow past `viewportWidth`),
 * clamping so narrow viewports never collapse the unobstructed region.
 */
export function computeEffectiveRightOcclusion(
  input: EffectiveRightOcclusionInput,
): EffectiveRightOcclusion {
  const gapPx = input.gapPx ?? DEFAULT_GAP_PX;
  const baseMarginPx = input.baseMarginPx ?? DEFAULT_BASE_MARGIN_PX;

  const mapWidth = input.mapRect.width;
  if (
    input.panelLeftPx === null ||
    !Number.isFinite(input.panelLeftPx) ||
    !Number.isFinite(mapWidth) ||
    mapWidth <= 0
  ) {
    return noOcclusion(baseMarginPx);
  }

  const effectiveRightEdge = Math.min(
    input.mapRect.right,
    input.viewportWidth,
    input.panelLeftPx - gapPx,
  );
  const rawUnobstructedWidth = effectiveRightEdge - input.mapRect.left;
  const minWidth = Math.min(
    mapWidth,
    Math.max(MIN_UNOBSTRUCTED_PX, mapWidth * MIN_UNOBSTRUCTED_RATIO),
  );
  const clampedUnobstructedWidth = Math.min(
    mapWidth,
    Math.max(minWidth, rawUnobstructedWidth),
  );
  const rightInsetPx = Math.max(0, Math.round(mapWidth - clampedUnobstructedWidth));
  const visibleWidthFraction = Math.min(1, Math.max(0, clampedUnobstructedWidth / mapWidth));

  const maxFitRightMargin = Math.max(
    baseMarginPx,
    Math.round(mapWidth - baseMarginPx - MIN_FIT_BOUNDS_INNER_WIDTH_PX),
  );
  const fitBoundsRightMarginPx = Math.min(
    maxFitRightMargin,
    rightInsetPx + baseMarginPx,
  );

  return {
    rightInsetPx,
    visibleWidthFraction,
    fitBoundsRightMarginPx,
  };
}

/**
 * Clips the eastern (`right`) edge of a Naver Land `{ left, right, top, bottom }`
 * bounds rectangle so Naver Land's listing/cluster queries center on the
 * unobstructed portion of the map.
 */
export function clipBoundsPosition(
  bounds: NaverBoundsPosition,
  visibleWidthFraction: number,
): NaverBoundsPosition {
  if (
    !Number.isFinite(visibleWidthFraction) ||
    visibleWidthFraction >= 0.999 ||
    visibleWidthFraction <= 0
  ) {
    return bounds;
  }
  const span = bounds.right - bounds.left;
  if (!Number.isFinite(span) || span <= 0) {
    return bounds;
  }
  return {
    ...bounds,
    right: bounds.left + span * visibleWidthFraction,
  };
}

function measureMapRect(located: LocatedNaverMainMap | null, doc: Document): HorizontalMapRect | null {
  const mapEl = located?.map.getElement?.() ?? doc.getElementById('main_map');
  if (!mapEl || typeof mapEl.getBoundingClientRect !== 'function') {
    return null;
  }
  const rect = mapEl.getBoundingClientRect();
  if (!Number.isFinite(rect.width) || rect.width <= 0) {
    return null;
  }
  return { left: rect.left, right: rect.right, width: rect.width };
}

export function createNaverMapViewportController(
  win: Window = window,
  doc: Document = document,
): NaverMapViewportController {
  let panelLeftPx: number | null = null;
  let lastAppliedPanelLeftPx: number | null = null;
  let wrappedMainMap: NaverMainMapLike | null = null;
  let originalGetBoundsPosition: (() => NaverBoundsPosition | null) | null = null;

  const restoreWrapper = (): void => {
    if (wrappedMainMap && originalGetBoundsPosition) {
      wrappedMainMap.getBoundsPosition = originalGetBoundsPosition;
    }
    wrappedMainMap = null;
    originalGetBoundsPosition = null;
  };

  const computeCurrentOcclusion = (
    located: LocatedNaverMainMap | null,
    baseMarginPx = DEFAULT_BASE_MARGIN_PX,
  ): EffectiveRightOcclusion => {
    const mapRect = measureMapRect(located, doc);
    if (!mapRect) {
      return noOcclusion(baseMarginPx);
    }
    return computeEffectiveRightOcclusion({
      mapRect,
      viewportWidth: win.innerWidth,
      panelLeftPx,
      baseMarginPx,
    });
  };

  const attachToLocated = (located: LocatedNaverMainMap | null): boolean => {
    if (!located || typeof located.mainMap.getBoundsPosition !== 'function') {
      return false;
    }
    if (wrappedMainMap === located.mainMap) {
      return true;
    }
    restoreWrapper();
    const orig = located.mainMap.getBoundsPosition;
    wrappedMainMap = located.mainMap;
    originalGetBoundsPosition = orig;

    located.mainMap.getBoundsPosition = function optihomeGetBoundsPosition(): NaverBoundsPosition | null {
      const raw = orig.call(this);
      if (!raw) {
        return raw;
      }
      const occlusion = computeCurrentOcclusion(located);
      return clipBoundsPosition(raw, occlusion.visibleWidthFraction);
    };
    return true;
  };

  return {
    ensureAttached(): boolean {
      const located = findNaverMainMap(win, doc);
      return attachToLocated(located);
    },

    setChatPanelOcclusion(nextPanelLeftPx: number | null): BridgeViewportOcclusionResult {
      const normalized =
        typeof nextPanelLeftPx === 'number' && Number.isFinite(nextPanelLeftPx)
          ? Math.round(nextPanelLeftPx)
          : null;
      panelLeftPx = normalized;

      const located = findNaverMainMap(win, doc);
      if (!located) {
        return { ok: true, mapFound: false, refreshed: false };
      }

      const wasAlreadyWrapped = wrappedMainMap === located.mainMap;
      if (!attachToLocated(located)) {
        return { ok: true, mapFound: true, refreshed: false };
      }

      const shouldRefresh = wasAlreadyWrapped
        ? lastAppliedPanelLeftPx !== normalized
        : normalized !== null;
      lastAppliedPanelLeftPx = normalized;

      let refreshed = false;
      if (shouldRefresh) {
        const naverWin = win as NaverWindow;
        const trigger = naverWin.naver?.maps?.Event?.trigger;
        if (typeof trigger === 'function') {
          try {
            trigger(located.map, 'idle');
            refreshed = true;
          } catch {
            refreshed = false;
          }
        }
      }

      return { ok: true, mapFound: true, refreshed };
    },

    getFitBoundsMargin(baseMarginPx = DEFAULT_BASE_MARGIN_PX): FitBoundsMargin {
      const located = findNaverMainMap(win, doc);
      const occlusion = computeCurrentOcclusion(located, baseMarginPx);
      return {
        top: baseMarginPx,
        right: occlusion.fitBoundsRightMarginPx,
        bottom: baseMarginPx,
        left: baseMarginPx,
      };
    },

    uninstall(): void {
      panelLeftPx = null;
      lastAppliedPanelLeftPx = null;
      restoreWrapper();
    },
  };
}
