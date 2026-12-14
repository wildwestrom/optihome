import { describe, expect, it, vi } from 'vitest';
import {
  clipBoundsPosition,
  computeEffectiveRightOcclusion,
  createNaverMapViewportController,
} from './naverMapViewport';
import type { NaverBoundsPosition, NaverMainMapLike, NaverWindow } from './naverMapLocator';

describe('computeEffectiveRightOcclusion', () => {
  it('returns no occlusion when the chat panel is closed', () => {
    const result = computeEffectiveRightOcclusion({
      mapRect: { left: 60, right: 1280, width: 1220 },
      viewportWidth: 1104,
      panelLeftPx: null,
    });

    expect(result).toEqual({
      rightInsetPx: 0,
      visibleWidthFraction: 1,
      fitBoundsRightMarginPx: 48,
    });
  });

  it('computes the unobstructed fraction and right inset between the left sidebar and open OptiHome panel', () => {
    // Map spans x=60..1280 (width 1220), panel starts at x=704 with 12px gap -> effective right = 692
    // Unobstructed width = 692 - 60 = 632; right inset = 1280 - 692 = 588
    const result = computeEffectiveRightOcclusion({
      mapRect: { left: 60, right: 1280, width: 1220 },
      viewportWidth: 1104,
      panelLeftPx: 704,
      gapPx: 12,
      baseMarginPx: 48,
    });

    expect(result.rightInsetPx).toBe(588);
    expect(result.visibleWidthFraction).toBeCloseTo(632 / 1220, 6);
    expect(result.fitBoundsRightMarginPx).toBe(636);
  });

  it('clamps occlusion on very narrow viewports so the unobstructed area never collapses', () => {
    // Map width 800 (x=60..860), panel covers almost everything (left=200)
    // Minimum unobstructed width = max(240, 800 * 0.35) = 280 -> max rightInsetPx = 520
    const result = computeEffectiveRightOcclusion({
      mapRect: { left: 60, right: 860, width: 800 },
      viewportWidth: 600,
      panelLeftPx: 200,
      gapPx: 12,
      baseMarginPx: 48,
    });

    expect(result.rightInsetPx).toBe(520);
    expect(result.visibleWidthFraction).toBeCloseTo(280 / 800, 6);
    expect(result.fitBoundsRightMarginPx).toBe(568);
  });
});

describe('clipBoundsPosition', () => {
  it('clips only the right longitude proportionally to visibleWidthFraction', () => {
    const bounds: NaverBoundsPosition = {
      left: 127.0,
      right: 127.2,
      top: 37.6,
      bottom: 37.4,
    };

    const clipped = clipBoundsPosition(bounds, 0.5);

    expect(clipped).toEqual({
      left: 127.0,
      right: 127.1,
      top: 37.6,
      bottom: 37.4,
    });
  });

  it('returns bounds unchanged when visibleWidthFraction is 1', () => {
    const bounds: NaverBoundsPosition = {
      left: 127.0,
      right: 127.2,
      top: 37.6,
      bottom: 37.4,
    };

    expect(clipBoundsPosition(bounds, 1)).toEqual(bounds);
  });
});

describe('createNaverMapViewportController', () => {
  function setupFakeNaverPage(mapRect = { left: 60, right: 1280, width: 1220 }) {
    const origBounds: NaverBoundsPosition = {
      left: 127.0,
      right: 127.2,
      top: 37.6,
      bottom: 37.4,
    };
    const trigger = vi.fn();
    const mapEl = document.createElement('div');
    mapEl.id = 'main_map';
    mapEl.getBoundingClientRect = () =>
      ({
        ...mapRect,
        top: 64,
        bottom: 889,
        height: 825,
        x: mapRect.left,
        y: 64,
        toJSON: () => ({}),
      }) as DOMRect;
    document.body.innerHTML = '';
    document.body.appendChild(mapEl);

    const map = {
      fitBounds: vi.fn(),
      setCenter: vi.fn(),
      getElement: () => mapEl,
    };
    const mainMap: NaverMainMapLike = {
      map,
      getBoundsPosition: vi.fn(() => ({ ...origBounds })),
    };

    const naverWin = window as NaverWindow;
    naverWin.mainMap = mainMap;
    naverWin.naver = {
      maps: {
        Event: { trigger },
      },
    };
    Object.defineProperty(window, 'innerWidth', { value: 1104, configurable: true });

    return { mainMap, map, trigger, origBounds };
  }

  it('wraps mainMap.getBoundsPosition to clip bounds when open, restores when closed, and triggers idle refresh on change', () => {
    const { mainMap, map, trigger } = setupFakeNaverPage();
    const controller = createNaverMapViewportController(window, document);

    const openRes = controller.setChatPanelOcclusion(704);
    expect(openRes).toEqual({ ok: true, mapFound: true, refreshed: true });
    expect(trigger).toHaveBeenCalledTimes(1);
    expect(trigger).toHaveBeenCalledWith(map, 'idle');

    const clipped = mainMap.getBoundsPosition?.();
    expect(clipped?.left).toBe(127.0);
    expect(clipped?.right).toBeCloseTo(127.0 + 0.2 * (632 / 1220), 6);

    const margin = controller.getFitBoundsMargin(48);
    expect(margin).toEqual({ top: 48, right: 636, bottom: 48, left: 48 });

    // Setting the same occlusion again does not re-trigger idle unnecessarily
    const repeatRes = controller.setChatPanelOcclusion(704);
    expect(repeatRes).toEqual({ ok: true, mapFound: true, refreshed: false });
    expect(trigger).toHaveBeenCalledTimes(1);

    // Closing the panel restores full bounds and triggers idle refresh
    const closeRes = controller.setChatPanelOcclusion(null);
    expect(closeRes).toEqual({ ok: true, mapFound: true, refreshed: true });
    expect(trigger).toHaveBeenCalledTimes(2);
    expect(mainMap.getBoundsPosition?.()).toEqual({
      left: 127.0,
      right: 127.2,
      top: 37.6,
      bottom: 37.4,
    });
    expect(controller.getFitBoundsMargin(48)).toEqual({
      top: 48,
      right: 48,
      bottom: 48,
      left: 48,
    });

    controller.uninstall();
  });

  it('refreshes once mainMap appears after an early mapFound: false, and skips refresh when getBoundsPosition is absent', () => {
    delete (window as NaverWindow).mainMap;
    delete (window as NaverWindow).naver;
    const controller = createNaverMapViewportController(window, document);

    // Panel opens before mainMap mounts
    expect(controller.setChatPanelOcclusion(704)).toEqual({
      ok: true,
      mapFound: false,
      refreshed: false,
    });

    // Map mounts with getBoundsPosition -> same panelLeftPx still attaches and refreshes
    const { trigger } = setupFakeNaverPage();
    expect(controller.setChatPanelOcclusion(704)).toEqual({
      ok: true,
      mapFound: true,
      refreshed: true,
    });
    expect(trigger).toHaveBeenCalledTimes(1);

    controller.uninstall();

    // Map without getBoundsPosition does not falsely trigger idle
    const { mainMap, trigger: trigger2 } = setupFakeNaverPage();
    delete mainMap.getBoundsPosition;
    const controller2 = createNaverMapViewportController(window, document);
    expect(controller2.setChatPanelOcclusion(704)).toEqual({
      ok: true,
      mapFound: true,
      refreshed: false,
    });
    expect(trigger2).not.toHaveBeenCalled();
    controller2.uninstall();
  });
});
