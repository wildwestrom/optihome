import {
  type CommuteOverlayState,
  type GeoBounds,
  type IsochroneGeometry,
  geometryToNaverRings,
} from '../shared/geo/isochrone';
import type { BridgeIsochronesResult } from '../shared/messaging/protocol';
import {
  type NaverMapLike,
  type NaverMapsNamespace,
  type NaverPolygonLike,
  type NaverWindow,
  findNaverMapInstance,
} from './naverMapLocator';

export interface PolygonStyle {
  readonly fillColor: string;
  readonly fillOpacity: number;
  readonly strokeColor: string;
  readonly strokeOpacity: number;
  readonly strokeWeight: number;
  readonly strokeStyle: 'solid' | 'shortdash' | 'dash' | 'dot';
  readonly zIndex: number;
}

export const REQUIRED_POLYGON_STYLE: PolygonStyle = {
  fillColor: '#2563eb',
  fillOpacity: 0.18,
  strokeColor: '#1d4ed8',
  strokeOpacity: 0.85,
  strokeWeight: 2.5,
  strokeStyle: 'solid',
  zIndex: 20,
};

export const PREFERRED_POLYGON_STYLES: readonly PolygonStyle[] = [
  {
    fillColor: '#f59e0b',
    fillOpacity: 0.1,
    strokeColor: '#d97706',
    strokeOpacity: 0.7,
    strokeWeight: 2,
    strokeStyle: 'shortdash',
    zIndex: 10,
  },
  {
    fillColor: '#8b5cf6',
    fillOpacity: 0.1,
    strokeColor: '#7c3aed',
    strokeOpacity: 0.7,
    strokeWeight: 2,
    strokeStyle: 'shortdash',
    zIndex: 10,
  },
  {
    fillColor: '#10b981',
    fillOpacity: 0.1,
    strokeColor: '#059669',
    strokeOpacity: 0.7,
    strokeWeight: 2,
    strokeStyle: 'shortdash',
    zIndex: 10,
  },
  {
    fillColor: '#ec4899',
    fillOpacity: 0.1,
    strokeColor: '#db2777',
    strokeOpacity: 0.7,
    strokeWeight: 2,
    strokeStyle: 'shortdash',
    zIndex: 10,
  },
];

export interface NaverMapOverlayManager {
  render(overlay: CommuteOverlayState, fitMap?: boolean): BridgeIsochronesResult;
  clear(): BridgeIsochronesResult;
}

function fitMapToBounds(
  map: NaverMapLike,
  naverMaps: NaverMapsNamespace,
  bounds: GeoBounds,
): void {
  if (!naverMaps.LatLng) {
    return;
  }
  if (naverMaps.LatLngBounds && typeof map.fitBounds === 'function') {
    const sw = new naverMaps.LatLng(bounds.south, bounds.west);
    const ne = new naverMaps.LatLng(bounds.north, bounds.east);
    const latLngBounds = new naverMaps.LatLngBounds(sw, ne);
    try {
      map.fitBounds(latLngBounds, { top: 48, right: 48, bottom: 48, left: 48 });
    } catch {
      map.fitBounds(latLngBounds);
    }
    return;
  }
  if (typeof map.setCenter === 'function') {
    const centerLat = (bounds.south + bounds.north) / 2;
    const centerLng = (bounds.west + bounds.east) / 2;
    map.setCenter(new naverMaps.LatLng(centerLat, centerLng));
  }
}

function drawGeometryPolygons(
  map: NaverMapLike,
  naverMaps: NaverMapsNamespace,
  geometry: IsochroneGeometry,
  style: PolygonStyle,
): NaverPolygonLike[] {
  if (!naverMaps.Polygon || !naverMaps.LatLng) {
    return [];
  }
  const PolygonCtor = naverMaps.Polygon;
  const LatLngCtor = naverMaps.LatLng;
  const ringSets = geometryToNaverRings(geometry);

  return ringSets.map((rings) => {
    const paths = rings.map((ring) =>
      ring.map((pt) => new LatLngCtor(pt.lat, pt.lng)),
    );
    return new PolygonCtor({
      map,
      paths,
      fillColor: style.fillColor,
      fillOpacity: style.fillOpacity,
      strokeColor: style.strokeColor,
      strokeOpacity: style.strokeOpacity,
      strokeWeight: style.strokeWeight,
      strokeStyle: style.strokeStyle,
      clickable: false,
      zIndex: style.zIndex,
    });
  });
}

export function createNaverMapOverlayManager(
  win: Window = window,
  doc: Document = document,
): NaverMapOverlayManager {
  let activePolygons: NaverPolygonLike[] = [];

  const detachAllPolygons = (): void => {
    for (const polygon of activePolygons) {
      try {
        polygon.setMap(null);
      } catch {
        // Ignore teardown errors if the map instance was recreated
      }
    }
    activePolygons = [];
  };

  return {
    clear(): BridgeIsochronesResult {
      detachAllPolygons();
      const map = findNaverMapInstance(win, doc);
      return {
        ok: true,
        mapFound: Boolean(map),
        renderedPolygonCount: 0,
      };
    },

    render(overlay: CommuteOverlayState, fitMap = true): BridgeIsochronesResult {
      detachAllPolygons();

      const naverWin = win as NaverWindow;
      const naverMaps = naverWin.naver?.maps;
      const map = findNaverMapInstance(win, doc);

      if (!naverMaps?.Polygon || !naverMaps.LatLng) {
        return {
          ok: false,
          mapFound: Boolean(map),
          renderedPolygonCount: 0,
          error: 'Naver Maps SDK (naver.maps.Polygon) is not available on this page.',
        };
      }
      if (!map) {
        return {
          ok: false,
          mapFound: false,
          renderedPolygonCount: 0,
          error: 'Could not locate fin.land.naver.com live naver.maps.Map instance (mainMap.map).',
        };
      }

      if (overlay.requiredZone) {
        activePolygons.push(
          ...drawGeometryPolygons(map, naverMaps, overlay.requiredZone, REQUIRED_POLYGON_STYLE),
        );
      }

      overlay.preferredOverlays.forEach((preferred, index) => {
        const style =
          PREFERRED_POLYGON_STYLES[index % PREFERRED_POLYGON_STYLES.length]!;
        activePolygons.push(
          ...drawGeometryPolygons(map, naverMaps, preferred.geometry, style),
        );
      });

      if (fitMap && overlay.fitBounds) {
        fitMapToBounds(map, naverMaps, overlay.fitBounds);
      }

      return {
        ok: true,
        mapFound: true,
        renderedPolygonCount: activePolygons.length,
      };
    },
  };
}
