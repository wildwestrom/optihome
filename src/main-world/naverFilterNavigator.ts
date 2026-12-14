import type {
  BridgeNavigateFilterUrlResult,
  FilterNavigationStrategy,
} from '../shared/messaging/protocol';
import { NAVER_URL_PARAMS } from '../shared/naverLand/filterUrl';

export type { FilterNavigationStrategy };
export type FilterNavigationResult = BridgeNavigateFilterUrlResult;

const NAVER_STORAGE_PREFIX = 'map_';
const MANAGED_NAVER_FILTER_KEYS = Object.values(NAVER_URL_PARAMS);

function syncNaverFilterLocalStorage(win: Window, url: URL): void {
  try {
    const storage = win.localStorage;
    if (!storage) {
      return;
    }
    for (const key of MANAGED_NAVER_FILTER_KEYS) {
      const value = url.searchParams.get(key);
      const storageKey = `${NAVER_STORAGE_PREFIX}${key}`;
      if (value === null) {
        storage.removeItem(storageKey);
      } else {
        storage.setItem(storageKey, value);
      }
    }
  } catch {
    // Ignore storage access restrictions (e.g. opaque origins in tests).
  }
}

export interface NextRouterLike {
  replace?: (
    url: string,
    as?: string,
    options?: { readonly shallow?: boolean },
  ) => Promise<boolean> | boolean;
  push?: (
    url: string,
    as?: string,
    options?: { readonly shallow?: boolean },
  ) => Promise<boolean> | boolean;
}

interface NextWindow extends Window {
  readonly next?: {
    readonly router?: NextRouterLike;
  };
}

/**
 * Updates the active `fin.land.naver.com/map` filter URL in the page's MAIN world
 * without a hard reload when possible:
 * 1. Next.js router shallow `replace` (or `push`), triggering native SPA re-fetching.
 * 2. `history.replaceState` + `PopStateEvent` dispatch as a generic SPA fallback.
 */
export async function navigateFilterUrl(
  win: Window,
  targetUrl: string,
): Promise<FilterNavigationResult> {
  const currentHref = win.location.href;
  let resolved: URL;
  try {
    resolved = new URL(targetUrl, currentHref);
  } catch (error) {
    return {
      ok: false,
      strategy: 'none',
      href: currentHref,
      error: error instanceof Error ? error.message : 'Invalid target URL',
    };
  }

  if (resolved.origin !== win.location.origin) {
    return {
      ok: false,
      strategy: 'none',
      href: currentHref,
      error: `Refusing cross-origin filter navigation to ${resolved.origin}`,
    };
  }

  if (resolved.toString() === currentHref) {
    return {
      ok: true,
      strategy: 'none',
      href: currentHref,
    };
  }

  syncNaverFilterLocalStorage(win, resolved);

  const relativeTarget = `${resolved.pathname}${resolved.search}${resolved.hash}`;
  const router = (win as NextWindow).next?.router;
  const routerNavigate =
    router && typeof router.replace === 'function'
      ? router.replace
      : router && typeof router.push === 'function'
        ? router.push
        : null;

  if (router && routerNavigate) {
    try {
      const navigated = await routerNavigate.call(router, relativeTarget, undefined, {
        shallow: true,
      });
      if (navigated !== false) {
        return {
          ok: true,
          strategy: 'next-router',
          href: win.location.href,
        };
      }
    } catch {
      // Fall through to History API + popstate strategy.
    }
  }

  try {
    win.history.replaceState(win.history.state, '', relativeTarget);
    const popStateEvent =
      typeof PopStateEvent === 'function'
        ? new PopStateEvent('popstate', { state: win.history.state })
        : new Event('popstate');
    win.dispatchEvent(popStateEvent);
    return {
      ok: true,
      strategy: 'history-popstate',
      href: win.location.href,
    };
  } catch (error) {
    return {
      ok: false,
      strategy: 'none',
      href: win.location.href,
      error: error instanceof Error ? error.message : 'Failed to update SPA URL',
    };
  }
}
