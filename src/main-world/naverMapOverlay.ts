import {
  COMMUTE_PALETTE,
  type CommuteColorToken,
  getCommuteColor,
} from '../shared/geo/commutePalette';
import {
  type CommuteOverlayLayer,
  type CommuteOverlayState,
  type GeoBounds,
  type IsochroneGeometry,
  geometryToNaverRings,
} from '../shared/geo/isochrone';
import type { BridgeIsochronesResult } from '../shared/messaging/protocol';
import {
  type NaverMapLike,
  type NaverMapsNamespace,
  type NaverMarkerLike,
  type NaverPolygonLike,
  type NaverWindow,
  findNaverMapInstance,
} from './naverMapLocator';
import {
  DEFAULT_FIT_BOUNDS_MARGIN_PX,
  type FitBoundsMargin,
} from './naverMapViewport';

export interface PolygonStyle {
  readonly fillColor: string;
  readonly fillOpacity: number;
  readonly strokeColor: string;
  readonly strokeOpacity: number;
  readonly strokeWeight: number;
  readonly strokeStyle: 'solid' | 'shortdash' | 'dash' | 'dot';
  readonly zIndex: number;
}

function buildSingleRequiredStyle(color: CommuteColorToken): PolygonStyle {
  return {
    fillColor: color.fill,
    fillOpacity: 0.18,
    strokeColor: color.stroke,
    strokeOpacity: 0.9,
    strokeWeight: 2.5,
    strokeStyle: 'solid',
    zIndex: 20,
  };
}

function buildIndividualRequiredStyle(color: CommuteColorToken): PolygonStyle {
  return {
    fillColor: color.fill,
    fillOpacity: 0,
    strokeColor: color.stroke,
    strokeOpacity: 0.9,
    strokeWeight: 2.2,
    strokeStyle: 'shortdash',
    zIndex: 15,
  };
}

function buildPreferredStyle(color: CommuteColorToken): PolygonStyle {
  return {
    fillColor: color.fill,
    fillOpacity: 0.1,
    strokeColor: color.stroke,
    strokeOpacity: 0.75,
    strokeWeight: 2,
    strokeStyle: 'shortdash',
    zIndex: 10,
  };
}

export const REQUIRED_POLYGON_STYLE: PolygonStyle = buildSingleRequiredStyle(
  COMMUTE_PALETTE[0]!,
);

export const INTERSECTION_POLYGON_STYLE: PolygonStyle = {
  fillColor: '#334155',
  fillOpacity: 0.14,
  strokeColor: '#0f172a',
  strokeOpacity: 0.85,
  strokeWeight: 2.5,
  strokeStyle: 'solid',
  zIndex: 22,
};

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

export interface NaverMapOverlayOptions {
  readonly getFitBoundsMargin?: () => FitBoundsMargin;
}

export interface NaverMapOverlayManager {
  render(overlay: CommuteOverlayState, fitMap?: boolean): BridgeIsochronesResult;
  clear(): BridgeIsochronesResult;
}

const DEFAULT_FIT_BOUNDS_MARGIN: FitBoundsMargin = {
  top: DEFAULT_FIT_BOUNDS_MARGIN_PX,
  right: DEFAULT_FIT_BOUNDS_MARGIN_PX,
  bottom: DEFAULT_FIT_BOUNDS_MARGIN_PX,
  left: DEFAULT_FIT_BOUNDS_MARGIN_PX,
};

function fitMapToBounds(
  map: NaverMapLike,
  naverMaps: NaverMapsNamespace,
  bounds: GeoBounds,
  margin: FitBoundsMargin,
): void {
  if (!naverMaps.LatLng) {
    return;
  }
  if (naverMaps.LatLngBounds && typeof map.fitBounds === 'function') {
    const sw = new naverMaps.LatLng(bounds.south, bounds.west);
    const ne = new naverMaps.LatLng(bounds.north, bounds.east);
    const latLngBounds = new naverMaps.LatLngBounds(sw, ne);
    try {
      map.fitBounds(latLngBounds, margin);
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

function drawDestinationLabel(
  map: NaverMapLike,
  naverMaps: NaverMapsNamespace,
  layer: CommuteOverlayLayer,
  color: CommuteColorToken,
): NaverMarkerLike | null {
  if (!naverMaps.Marker || !naverMaps.LatLng) {
    return null;
  }
  const labelText = escapeHtml(
    `${layer.constraint.label} ${layer.constraint.maxTravelMinutes}분`,
  );
  const content = `<div style="display:inline-flex;align-items:center;gap:5px;padding:4px 9px;border-radius:999px;background:${color.labelBg};color:${color.labelText};border:1.5px solid ${color.stroke};font-size:12px;font-weight:700;line-height:1.2;white-space:nowrap;box-shadow:0 2px 6px rgba(15,23,42,0.18);transform:translate(-50%,-50%);pointer-events:none;font-family:-apple-system,BlinkMacSystemFont,'Noto Sans KR',sans-serif;"><span style="width:8px;height:8px;border-radius:999px;background:${color.stroke};flex:none;"></span><span>${labelText}</span></div>`;

  return new naverMaps.Marker({
    map,
    position: new naverMaps.LatLng(layer.center.lat, layer.center.lng),
    icon: { content },
    clickable: false,
    zIndex: 30,
  });
}

function detachOverlays(items: readonly { setMap(map: NaverMapLike | null): void }[]): void {
  for (const item of items) {
    try {
      item.setMap(null);
    } catch {
      // Ignore teardown errors if the map instance was recreated
    }
  }
}

export function createNaverMapOverlayManager(
  win: Window = window,
  doc: Document = document,
  options?: NaverMapOverlayOptions,
): NaverMapOverlayManager {
  let activePolygons: NaverPolygonLike[] = [];
  let activeMarkers: NaverMarkerLike[] = [];

  const detachAll = (): void => {
    detachOverlays(activePolygons);
    activePolygons = [];
    detachOverlays(activeMarkers);
    activeMarkers = [];
  };

  const renderLayer = (
    map: NaverMapLike,
    naverMaps: NaverMapsNamespace,
    layer: CommuteOverlayLayer,
    color: CommuteColorToken,
    style: PolygonStyle,
  ): void => {
    activePolygons.push(...drawGeometryPolygons(map, naverMaps, layer.geometry, style));
    const marker = drawDestinationLabel(map, naverMaps, layer, color);
    if (marker) {
      activeMarkers.push(marker);
    }
  };

  return {
    clear(): BridgeIsochronesResult {
      detachAll();
      const map = findNaverMapInstance(win, doc);
      return {
        ok: true,
        mapFound: Boolean(map),
        renderedPolygonCount: 0,
      };
    },

    render(overlay: CommuteOverlayState, fitMap = true): BridgeIsochronesResult {
      detachAll();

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

      const requiredLayers = overlay.requiredOverlays ?? [];

      if (requiredLayers.length >= 2) {
        requiredLayers.forEach((layer, idx) => {
          const color = getCommuteColor(layer.colorIndex ?? idx);
          renderLayer(map, naverMaps, layer, color, buildIndividualRequiredStyle(color));
        });

        if (overlay.requiredZone) {
          activePolygons.push(
            ...drawGeometryPolygons(
              map,
              naverMaps,
              overlay.requiredZone,
              INTERSECTION_POLYGON_STYLE,
            ),
          );
        }
      } else if (overlay.requiredZone) {
        const singleLayer = requiredLayers[0];
        const color = getCommuteColor(singleLayer?.colorIndex ?? 0);
        if (singleLayer) {
          renderLayer(map, naverMaps, singleLayer, color, buildSingleRequiredStyle(color));
        } else {
          activePolygons.push(
            ...drawGeometryPolygons(
              map,
              naverMaps,
              overlay.requiredZone,
              buildSingleRequiredStyle(color),
            ),
          );
        }
      }

      overlay.preferredOverlays.forEach((preferred, index) => {
        const fallbackIndex =
          requiredLayers.length + index + (requiredLayers.length === 0 && overlay.requiredZone ? 1 : 0);
        const color = getCommuteColor(preferred.colorIndex ?? fallbackIndex);
        renderLayer(map, naverMaps, preferred, color, buildPreferredStyle(color));
      });

      if (fitMap && overlay.fitBounds) {
        const margin = options?.getFitBoundsMargin?.() ?? DEFAULT_FIT_BOUNDS_MARGIN;
        fitMapToBounds(map, naverMaps, overlay.fitBounds, margin);
      }

      return {
        ok: true,
        mapFound: true,
        renderedPolygonCount: activePolygons.length,
      };
    },
  };
}
