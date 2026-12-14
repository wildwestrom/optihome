import type { MultiPolygon, Polygon } from 'geojson';
import { describe, expect, it, vi } from 'vitest';
import { createCommuteConstraint } from '../shared/domain/commute';
import type { CommuteOverlayState } from '../shared/geo/isochrone';
import { findNaverMapInstance } from './naverMapLocator';
import {
  REQUIRED_POLYGON_STYLE,
  createNaverMapOverlayManager,
} from './naverMapOverlay';

function makeBox(minLng: number, minLat: number, maxLng: number, maxLat: number): Polygon {
  return {
    type: 'Polygon',
    coordinates: [
      [
        [minLng, minLat],
        [maxLng, minLat],
        [maxLng, maxLat],
        [minLng, maxLat],
        [minLng, minLat],
      ],
    ],
  };
}

interface MockPolygonInstance {
  options: Record<string, unknown>;
  setMap: ReturnType<typeof vi.fn>;
}

function createFakeNaverEnvironment() {
  const createdPolygons: MockPolygonInstance[] = [];
  const fitBounds = vi.fn();
  const setCenter = vi.fn();

  class FakeMap {
    fitBounds = fitBounds;
    setCenter = setCenter;
  }

  class FakeLatLng {
    constructor(
      public readonly lat: number,
      public readonly lng: number,
    ) {}
  }

  class FakeLatLngBounds {
    constructor(
      public readonly sw: FakeLatLng,
      public readonly ne: FakeLatLng,
    ) {}
  }

  class FakePolygon {
    public readonly options: Record<string, unknown>;
    public readonly setMap = vi.fn();

    constructor(options: Record<string, unknown>) {
      this.options = options;
      createdPolygons.push(this);
    }
  }

  const mapInstance = new FakeMap();

  const fakeDoc = document.implementation.createHTMLDocument('fin.land.naver.com');
  const nextRoot = fakeDoc.createElement('div');
  nextRoot.id = '__next';
  fakeDoc.body.appendChild(nextRoot);

  // Attach a React Context.Provider fiber holding mainMap.map
  const providerFiber = {
    memoizedProps: {
      value: {
        mainMap: {
          map: mapInstance,
        },
      },
    },
    child: null,
    sibling: null,
    return: null,
  };
  const rootFiber = {
    memoizedProps: {},
    child: providerFiber,
    sibling: null,
    return: null,
  };
  (nextRoot as unknown as Record<string, unknown>).__reactFiber$test123 = rootFiber;

  const fakeWin = {
    naver: {
      maps: {
        Map: FakeMap,
        LatLng: FakeLatLng,
        LatLngBounds: FakeLatLngBounds,
        Polygon: FakePolygon,
      },
    },
  } as unknown as Window;

  return {
    fakeWin,
    fakeDoc,
    mapInstance,
    createdPolygons,
    fitBounds,
    setCenter,
    FakeLatLng,
    FakeLatLngBounds,
  };
}

describe('naverMapOverlay', () => {
  it('locates fin.land.naver.com live naver.maps.Map instance via React fiber context mainMap.map', () => {
    const { fakeWin, fakeDoc, mapInstance } = createFakeNaverEnvironment();

    const found = findNaverMapInstance(fakeWin, fakeDoc);
    expect(found).toBe(mapInstance);
  });

  it('locates mainMap.map stored inside a React hook memoizedState', () => {
    const { fakeWin, mapInstance } = createFakeNaverEnvironment();
    const fakeDoc = document.implementation.createHTMLDocument('hook-test');
    const el = fakeDoc.createElement('div');
    fakeDoc.body.appendChild(el);
    (el as unknown as Record<string, unknown>).__reactFiber$hook = {
      memoizedState: {
        memoizedState: { unrelated: true },
        next: {
          memoizedState: { current: { mainMap: { map: mapInstance } } },
          next: null,
        },
      },
      child: null,
      sibling: null,
      return: null,
    };

    expect(findNaverMapInstance(fakeWin, fakeDoc)).toBe(mapInstance);
  });

  it('renders required and visually distinct preferred native naver.maps.Polygon overlays and fits bounds', () => {
    const { fakeWin, fakeDoc, mapInstance, createdPolygons, fitBounds } =
      createFakeNaverEnvironment();
    const manager = createNaverMapOverlayManager(fakeWin, fakeDoc);

    const overlay: CommuteOverlayState = {
      requiredZone: makeBox(127.0, 37.48, 127.1, 37.55),
      requiredIntersectionEmpty: false,
      preferredOverlays: [
        {
          constraint: createCommuteConstraint({
            label: '성수역',
            maxTravelMinutes: 20,
            priority: 'preferred',
            transportMode: 'walking',
          }),
          center: { lat: 37.5446, lng: 127.056 },
          geometry: makeBox(127.04, 37.53, 127.08, 37.56),
        },
      ],
      fitBounds: { south: 37.48, west: 127.0, north: 37.55, east: 127.1 },
    };

    const result = manager.render(overlay, true);

    expect(result).toEqual({
      ok: true,
      mapFound: true,
      renderedPolygonCount: 2,
    });
    expect(createdPolygons).toHaveLength(2);

    const requiredPoly = createdPolygons[0]!;
    const preferredPoly = createdPolygons[1]!;

    expect(requiredPoly.options.map).toBe(mapInstance);
    expect(requiredPoly.options.fillColor).toBe(REQUIRED_POLYGON_STYLE.fillColor);
    expect(requiredPoly.options.strokeStyle).toBe('solid');

    // Preferred overlay must have visually distinct soft style
    expect(preferredPoly.options.map).toBe(mapInstance);
    expect(preferredPoly.options.fillColor).not.toBe(requiredPoly.options.fillColor);
    expect(preferredPoly.options.strokeStyle).toBe('shortdash');
    expect(Number(preferredPoly.options.fillOpacity)).toBeLessThan(
      Number(requiredPoly.options.fillOpacity),
    );

    // Map pans & zooms to fit the active zone
    expect(fitBounds).toHaveBeenCalledTimes(1);
    const [boundsArg] = fitBounds.mock.calls[0]!;
    expect(boundsArg.sw).toEqual({ lat: 37.48, lng: 127.0 });
    expect(boundsArg.ne).toEqual({ lat: 37.55, lng: 127.1 });
  });

  it('renders distinct colored outlines for 2+ required isochrones beneath the filled intersection', () => {
    const { fakeWin, fakeDoc, createdPolygons } = createFakeNaverEnvironment();
    const manager = createNaverMapOverlayManager(fakeWin, fakeDoc);

    const overlay: CommuteOverlayState = {
      requiredOverlays: [
        {
          constraint: createCommuteConstraint({
            label: '강남역',
            maxTravelMinutes: 35,
            priority: 'required',
          }),
          center: { lat: 37.4979, lng: 127.0276 },
          geometry: makeBox(126.95, 37.45, 127.1, 37.55),
          colorIndex: 0,
        },
        {
          constraint: createCommuteConstraint({
            label: '여의도역',
            maxTravelMinutes: 45,
            priority: 'required',
          }),
          center: { lat: 37.5216, lng: 126.924 },
          geometry: makeBox(126.85, 37.48, 127.02, 37.58),
          colorIndex: 1,
        },
      ],
      requiredZone: makeBox(126.95, 37.48, 127.02, 37.55),
      requiredIntersectionEmpty: false,
      preferredOverlays: [],
      fitBounds: { south: 37.48, west: 126.95, north: 37.55, east: 127.02 },
    };

    const result = manager.render(overlay, false);

    expect(result).toEqual({
      ok: true,
      mapFound: true,
      renderedPolygonCount: 3,
    });
    expect(createdPolygons).toHaveLength(3);

    const gangnamPoly = createdPolygons[0]!;
    const yeouidoPoly = createdPolygons[1]!;
    const intersectionPoly = createdPolygons[2]!;

    // Two required outlines have distinct colors from the palette with no fill
    expect(gangnamPoly.options.strokeColor).not.toBe(yeouidoPoly.options.strokeColor);
    expect(gangnamPoly.options.fillOpacity).toBe(0);
    expect(yeouidoPoly.options.fillOpacity).toBe(0);
    expect(gangnamPoly.options.strokeStyle).toBe('shortdash');
    expect(yeouidoPoly.options.strokeStyle).toBe('shortdash');
    expect(Number(gangnamPoly.options.zIndex)).toBeLessThan(
      Number(intersectionPoly.options.zIndex),
    );

    // Intersection sits on top with solid stroke & stronger fill
    expect(intersectionPoly.options.strokeStyle).toBe('solid');
    expect(Number(intersectionPoly.options.fillOpacity)).toBeGreaterThan(
      Number(gangnamPoly.options.fillOpacity),
    );
  });

  it('cleanly removes previous polygons when updating constraints or clearing', () => {
    const { fakeWin, fakeDoc, createdPolygons } = createFakeNaverEnvironment();
    const manager = createNaverMapOverlayManager(fakeWin, fakeDoc);

    const multi: MultiPolygon = {
      type: 'MultiPolygon',
      coordinates: [
        makeBox(127.0, 37.48, 127.05, 37.52).coordinates,
        makeBox(127.08, 37.48, 127.12, 37.52).coordinates,
      ],
    };

    manager.render({
      requiredZone: multi,
      requiredIntersectionEmpty: false,
      preferredOverlays: [],
      fitBounds: null,
    });
    expect(createdPolygons).toHaveLength(2);

    // Re-render with a single polygon: previous 2 must be detached with setMap(null)
    manager.render({
      requiredZone: makeBox(126.9, 37.5, 127.0, 37.56),
      requiredIntersectionEmpty: false,
      preferredOverlays: [],
      fitBounds: null,
    });
    expect(createdPolygons[0]!.setMap).toHaveBeenCalledWith(null);
    expect(createdPolygons[1]!.setMap).toHaveBeenCalledWith(null);
    expect(createdPolygons).toHaveLength(3);

    // Clear removes the remaining polygon
    const clearResult = manager.clear();
    expect(clearResult.ok).toBe(true);
    expect(clearResult.renderedPolygonCount).toBe(0);
    expect(createdPolygons[2]!.setMap).toHaveBeenCalledWith(null);
  });

  it('returns mapFound: false without throwing when Naver Maps or mainMap.map is absent', () => {
    const emptyDoc = document.implementation.createHTMLDocument('empty');
    const emptyWin = {} as unknown as Window;
    const manager = createNaverMapOverlayManager(emptyWin, emptyDoc);

    const result = manager.render({
      requiredZone: makeBox(127.0, 37.48, 127.1, 37.55),
      requiredIntersectionEmpty: false,
      preferredOverlays: [],
      fitBounds: null,
    });

    expect(result.ok).toBe(false);
    expect(result.mapFound).toBe(false);
    expect(result.renderedPolygonCount).toBe(0);
    expect(result.error).toBeTruthy();
  });

  it('passes dynamic asymmetric margins from getFitBoundsMargin to map.fitBounds', () => {
    const { fakeWin, fakeDoc, fitBounds } = createFakeNaverEnvironment();
    const customMargin = { top: 48, right: 636, bottom: 48, left: 48 };
    const manager = createNaverMapOverlayManager(fakeWin, fakeDoc, {
      getFitBoundsMargin: () => customMargin,
    });

    const result = manager.render({
      requiredZone: makeBox(127.0, 37.48, 127.1, 37.55),
      requiredIntersectionEmpty: false,
      preferredOverlays: [],
      fitBounds: { south: 37.48, west: 127.0, north: 37.55, east: 127.1 },
    });

    expect(result.ok).toBe(true);
    expect(fitBounds).toHaveBeenCalledTimes(1);
    expect(fitBounds.mock.calls[0]?.[1]).toEqual(customMargin);
  });
});
