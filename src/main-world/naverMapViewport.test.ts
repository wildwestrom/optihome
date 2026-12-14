import { describe, expect, it } from 'vitest';
import type { NaverBoundsPosition, NaverWindow } from './naverMapLocator';
import {
  clipBoundsPosition,
  computeEffectiveRightOcclusion,
  createNaverMapViewportController,
} from './naverMapViewport';
import { installFakeNaverMapFixture } from './testFixtures/fakeNaverMap';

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
  it('wraps mainMap.getBoundsPosition to clip bounds when open, restores when closed, and triggers idle refresh on change', () => {
    const { mainMap, map, trigger } = installFakeNaverMapFixture();
    const controller = createNaverMapViewportController(window, document);

    const openRes = controller.setChatPanelLeftEdge(704);
    expect(openRes).toEqual({ mapFound: true, refreshed: true });
    expect(trigger).toHaveBeenCalledTimes(1);
    expect(trigger).toHaveBeenCalledWith(map, 'idle');

    const clipped = mainMap.getBoundsPosition?.();
    expect(clipped?.left).toBe(127.0);
    expect(clipped?.right).toBeCloseTo(127.0 + 0.2 * (632 / 1220), 6);

    const margin = controller.getFitBoundsMargin();
    expect(margin).toEqual({ top: 48, right: 636, bottom: 48, left: 48 });

    // Setting the same left edge again does not re-trigger idle unnecessarily
    const repeatRes = controller.setChatPanelLeftEdge(704);
    expect(repeatRes).toEqual({ mapFound: true, refreshed: false });
    expect(trigger).toHaveBeenCalledTimes(1);

    // Closing the panel restores full bounds and triggers idle refresh
    const closeRes = controller.setChatPanelLeftEdge(null);
    expect(closeRes).toEqual({ mapFound: true, refreshed: true });
    expect(trigger).toHaveBeenCalledTimes(2);
    expect(mainMap.getBoundsPosition?.()).toEqual({
      left: 127.0,
      right: 127.2,
      top: 37.6,
      bottom: 37.4,
    });
    expect(controller.getFitBoundsMargin()).toEqual({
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
    expect(controller.setChatPanelLeftEdge(704)).toEqual({
      mapFound: false,
      refreshed: false,
    });

    // Map mounts with getBoundsPosition -> same panelLeftPx still attaches and refreshes
    const { trigger } = installFakeNaverMapFixture();
    expect(controller.setChatPanelLeftEdge(704)).toEqual({
      mapFound: true,
      refreshed: true,
    });
    expect(trigger).toHaveBeenCalledTimes(1);

    controller.uninstall();

    // Map without getBoundsPosition does not falsely trigger idle
    const { mainMap, trigger: trigger2 } = installFakeNaverMapFixture();
    delete mainMap.getBoundsPosition;
    const controller2 = createNaverMapViewportController(window, document);
    expect(controller2.setChatPanelLeftEdge(704)).toEqual({
      mapFound: true,
      refreshed: false,
    });
    expect(trigger2).not.toHaveBeenCalled();
    controller2.uninstall();
  });

  it('triggers idle refresh when closing the panel after a deferred ensureAttached() wrapped mainMap', () => {
    delete (window as NaverWindow).mainMap;
    delete (window as NaverWindow).naver;
    const controller = createNaverMapViewportController(window, document);

    // Panel opens before mainMap mounts
    expect(controller.setChatPanelLeftEdge(704)).toEqual({
      mapFound: false,
      refreshed: false,
    });

    // Later, mainMap mounts and ensureAttached() wraps it (e.g. during isochrone render)
    const { mainMap, map, trigger } = installFakeNaverMapFixture();
    expect(controller.ensureAttached()).toBe(true);
    expect(mainMap.getBoundsPosition?.()?.right).toBeCloseTo(127.0 + 0.2 * (632 / 1220), 6);

    // Closing the panel must detect the transition from 704 -> null and trigger idle
    expect(controller.setChatPanelLeftEdge(null)).toEqual({
      mapFound: true,
      refreshed: true,
    });
    expect(trigger).toHaveBeenCalledTimes(1);
    expect(trigger).toHaveBeenCalledWith(map, 'idle');
    expect(mainMap.getBoundsPosition?.()?.right).toBe(127.2);

    controller.uninstall();
  });
});
