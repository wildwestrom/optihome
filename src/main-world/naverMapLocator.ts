import { isRecord } from '../shared/guards';

export interface NaverLatLngLike {
  readonly lat?: number | (() => number);
  readonly lng?: number | (() => number);
}

export interface NaverLatLngBoundsLike {
  readonly sw?: NaverLatLngLike;
  readonly ne?: NaverLatLngLike;
}

export interface NaverBoundsPosition {
  readonly left: number;
  readonly right: number;
  readonly top: number;
  readonly bottom: number;
}

export interface NaverMapLike {
  fitBounds?: (
    bounds: NaverLatLngBoundsLike,
    margin?: { top?: number; right?: number; bottom?: number; left?: number } | number,
  ) => void;
  setCenter?: (center: NaverLatLngLike) => void;
  getElement?: () => HTMLElement | null;
}

export interface NaverMainMapLike {
  readonly map?: NaverMapLike;
  getBoundsPosition?: () => NaverBoundsPosition | null;
}

export interface NaverPolygonOptions {
  readonly map: NaverMapLike;
  readonly paths: NaverLatLngLike[][];
  readonly fillColor: string;
  readonly fillOpacity: number;
  readonly strokeColor: string;
  readonly strokeOpacity: number;
  readonly strokeWeight: number;
  readonly strokeStyle: 'solid' | 'shortdash' | 'dash' | 'dot';
  readonly clickable: boolean;
  readonly zIndex: number;
}

export interface NaverPolygonLike {
  setMap(map: NaverMapLike | null): void;
}

export interface NaverMarkerOptions {
  readonly map: NaverMapLike;
  readonly position: NaverLatLngLike;
  readonly icon: {
    readonly content: string;
    readonly anchor?: unknown;
  };
  readonly clickable?: boolean;
  readonly zIndex?: number;
}

export interface NaverMarkerLike {
  setMap(map: NaverMapLike | null): void;
}

export interface NaverMapsNamespace {
  readonly Map?: new (...args: unknown[]) => NaverMapLike;
  readonly LatLng?: new (lat: number, lng: number) => NaverLatLngLike;
  readonly LatLngBounds?: new (
    sw: NaverLatLngLike,
    ne: NaverLatLngLike,
  ) => NaverLatLngBoundsLike;
  readonly Polygon?: new (options: NaverPolygonOptions) => NaverPolygonLike;
  readonly Marker?: new (options: NaverMarkerOptions) => NaverMarkerLike;
  readonly Event?: {
    readonly trigger?: (target: unknown, eventName: string, eventObject?: unknown) => void;
  };
}

export interface NaverWindow extends Window {
  naver?: {
    maps?: NaverMapsNamespace;
  };
  mainMap?: NaverMainMapLike;
}

interface FiberLike {
  memoizedProps?: unknown;
  memoizedState?: unknown;
  stateNode?: unknown;
  child?: FiberLike | null;
  sibling?: FiberLike | null;
  return?: FiberLike | null;
}

function isNaverMapInstance(
  candidate: unknown,
  naverMaps: NaverMapsNamespace | undefined,
): candidate is NaverMapLike {
  if (!isRecord(candidate)) {
    return false;
  }
  if (naverMaps?.Map && candidate instanceof naverMaps.Map) {
    return true;
  }
  return (
    typeof candidate.fitBounds === 'function' &&
    typeof candidate.setCenter === 'function'
  );
}

export interface LocatedNaverMainMap {
  readonly mainMap: NaverMainMapLike;
  readonly map: NaverMapLike;
}

function extractMainMapFromContainer(
  container: unknown,
  naverMaps: NaverMapsNamespace | undefined,
): LocatedNaverMainMap | null {
  if (!isRecord(container)) {
    return null;
  }
  const mainMap = container.mainMap;
  if (isRecord(mainMap) && isNaverMapInstance(mainMap.map, naverMaps)) {
    return { mainMap: mainMap as NaverMainMapLike, map: mainMap.map };
  }
  if (isRecord(container.current)) {
    const refMainMap = container.current.mainMap;
    if (isRecord(refMainMap) && isNaverMapInstance(refMainMap.map, naverMaps)) {
      return { mainMap: refMainMap as NaverMainMapLike, map: refMainMap.map };
    }
  }
  return null;
}

function extractMapFromFiber(
  fiber: FiberLike,
  naverMaps: NaverMapsNamespace | undefined,
): LocatedNaverMainMap | null {
  if (isRecord(fiber.memoizedProps)) {
    const direct = extractMainMapFromContainer(fiber.memoizedProps, naverMaps);
    if (direct) return direct;

    const fromContextValue = extractMainMapFromContainer(
      fiber.memoizedProps.value,
      naverMaps,
    );
    if (fromContextValue) return fromContextValue;
  }

  const fromStateNode = extractMainMapFromContainer(fiber.stateNode, naverMaps);
  if (fromStateNode) return fromStateNode;

  // Walk React hook linked list (`memoizedState` -> `.next`)
  let hook: unknown = fiber.memoizedState;
  let hookSteps = 0;
  while (isRecord(hook) && hookSteps < 32) {
    hookSteps += 1;
    const fromHook = extractMainMapFromContainer(hook.memoizedState, naverMaps);
    if (fromHook) return fromHook;
    hook = hook.next;
  }

  return null;
}

function getReactFiberFromElement(element: Element): FiberLike | null {
  const record = element as unknown as Record<string, unknown>;
  for (const key of Object.keys(record)) {
    if (
      key.startsWith('__reactFiber$') ||
      key.startsWith('__reactInternalInstance$')
    ) {
      const value = record[key];
      if (isRecord(value)) {
        return value as FiberLike;
      }
    }
  }
  return null;
}

function collectCandidateElements(doc: Document): Element[] {
  const elements = new Set<Element>();
  const prioritySelectors = ['#__next', '#map', '[class*="map"]', '[class*="Map"]'];
  for (const selector of prioritySelectors) {
    try {
      const el = doc.querySelector(selector);
      if (el) elements.add(el);
    } catch {
      // Ignore invalid selector in unusual DOMs
    }
  }
  if (doc.body) {
    elements.add(doc.body);
    for (const child of Array.from(doc.body.children)) {
      elements.add(child);
    }
  }
  return Array.from(elements);
}

/**
 * Locates `fin.land.naver.com`'s live `mainMap` wrapper and `naver.maps.Map`
 * instance by inspecting `window.mainMap` and the page's React fiber tree.
 */
export function findNaverMainMap(
  win: Window = window,
  doc: Document = document,
): LocatedNaverMainMap | null {
  const naverWin = win as NaverWindow;
  const naverMaps = naverWin.naver?.maps;

  if (naverWin.mainMap && isNaverMapInstance(naverWin.mainMap.map, naverMaps)) {
    return { mainMap: naverWin.mainMap, map: naverWin.mainMap.map };
  }

  const visited = new Set<FiberLike>();
  const queue: FiberLike[] = [];

  for (const el of collectCandidateElements(doc)) {
    const fiber = getReactFiberFromElement(el);
    if (fiber && !visited.has(fiber)) {
      visited.add(fiber);
      queue.push(fiber);
    }
  }

  const maxVisited = 4000;
  while (queue.length > 0 && visited.size <= maxVisited) {
    const current = queue.shift()!;
    const found = extractMapFromFiber(current, naverMaps);
    if (found) {
      return found;
    }

    const neighbors = [current.child, current.sibling, current.return];
    for (const neighbor of neighbors) {
      if (neighbor && !visited.has(neighbor)) {
        visited.add(neighbor);
        queue.push(neighbor);
      }
    }
  }

  return null;
}

/**
 * Locates `fin.land.naver.com`'s live `naver.maps.Map` instance (`mainMap.map`)
 * by inspecting the page's React fiber tree (per ADR 0002).
 */
export function findNaverMapInstance(
  win: Window = window,
  doc: Document = document,
): NaverMapLike | null {
  return findNaverMainMap(win, doc)?.map ?? null;
}
