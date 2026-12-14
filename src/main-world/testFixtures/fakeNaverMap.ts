import { vi } from 'vitest';
import type {
  NaverBoundsPosition,
  NaverLatLngLike,
  NaverMainMapLike,
  NaverWindow,
} from '../naverMapLocator';

export interface FakeNaverMapFixtureOptions {
  readonly mapRect?: { readonly left: number; readonly right: number; readonly width: number };
  readonly viewportWidth?: number;
  readonly bounds?: NaverBoundsPosition;
}

export function installFakeNaverMapFixture(options: FakeNaverMapFixtureOptions = {}) {
  const mapRect = options.mapRect ?? { left: 60, right: 1280, width: 1220 };
  const viewportWidth = options.viewportWidth ?? 1104;
  const origBounds: NaverBoundsPosition = options.bounds ?? {
    left: 127.0,
    right: 127.2,
    top: 37.6,
    bottom: 37.4,
  };

  const trigger = vi.fn();
  const fitBounds = vi.fn();
  const setCenter = vi.fn();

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
  Object.defineProperty(window, 'innerWidth', { value: viewportWidth, configurable: true });

  class FakeLatLng {
    constructor(
      public readonly lat: number,
      public readonly lng: number,
    ) {}
  }
  class FakeLatLngBounds {
    constructor(
      public readonly sw: NaverLatLngLike,
      public readonly ne: NaverLatLngLike,
    ) {}
  }
  class FakePolygon {
    setMap() {
      return undefined;
    }
  }

  const map = {
    fitBounds,
    setCenter,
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
      LatLng: FakeLatLng,
      LatLngBounds: FakeLatLngBounds,
      Polygon: FakePolygon,
      Event: { trigger },
    },
  };

  return { mainMap, map, mapEl, trigger, fitBounds, setCenter, origBounds };
}
