import { describe, expect, it, vi } from 'vitest';
import { navigateFilterUrl, type NextRouterLike } from './naverFilterNavigator';

function createFakeWindow(
  initialHref: string,
  nextRouter?: NextRouterLike,
): {
  win: Window;
  popstateEvents: PopStateEvent[];
  replaceStateSpy: ReturnType<typeof vi.fn>;
} {
  let currentHref = initialHref;
  const popstateEvents: PopStateEvent[] = [];

  const replaceStateSpy = vi.fn((_state: unknown, _unused: string, url?: string | URL | null) => {
    if (url != null) {
      currentHref = new URL(String(url), currentHref).toString();
    }
  });

  const target = new EventTarget();
  target.addEventListener('popstate', (event) => {
    popstateEvents.push(event as PopStateEvent);
  });

  const fakeWin = {
    location: {
      get href() {
        return currentHref;
      },
      get origin() {
        return new URL(currentHref).origin;
      },
    },
    history: {
      state: { idx: 0 },
      replaceState: replaceStateSpy,
    },
    dispatchEvent: (event: Event) => target.dispatchEvent(event),
    ...(nextRouter ? { next: { router: nextRouter } } : {}),
  } as unknown as Window;

  return { win: fakeWin, popstateEvents, replaceStateSpy };
}

describe('naverFilterNavigator', () => {
  it('returns strategy=none without navigating when target URL matches current href', async () => {
    const initial = 'https://fin.land.naver.com/map?realEstateTypes=A01';
    const replace = vi.fn();
    const { win, popstateEvents, replaceStateSpy } = createFakeWindow(initial, { replace });

    const result = await navigateFilterUrl(win, initial);

    expect(result).toEqual({
      ok: true,
      strategy: 'none',
      href: initial,
    });
    expect(replace).not.toHaveBeenCalled();
    expect(replaceStateSpy).not.toHaveBeenCalled();
    expect(popstateEvents).toHaveLength(0);
  });

  it('prefers Next.js router shallow replace when window.next.router is available', async () => {
    const initial = 'https://fin.land.naver.com/map?center=37.5-127.0';
    const nextHref = 'https://fin.land.naver.com/map?center=37.5-127.0&realEstateTypes=A01&tradeTypes=B1';
    let current = initial;

    const replace = vi.fn(async (url: string) => {
      current = new URL(url, current).toString();
      return true;
    });

    const win = {
      location: {
        get href() {
          return current;
        },
        get origin() {
          return new URL(current).origin;
        },
      },
      history: {
        state: {},
        replaceState: vi.fn(),
      },
      dispatchEvent: vi.fn(),
      next: { router: { replace } },
    } as unknown as Window;

    const result = await navigateFilterUrl(win, nextHref);

    expect(replace).toHaveBeenCalledWith(
      '/map?center=37.5-127.0&realEstateTypes=A01&tradeTypes=B1',
      undefined,
      { shallow: true },
    );
    expect(result).toEqual({
      ok: true,
      strategy: 'next-router',
      href: nextHref,
    });
  });

  it('falls back to history.replaceState and popstate when Next.js router is absent', async () => {
    const initial = 'https://fin.land.naver.com/map?center=37.5-127.0';
    const nextHref = 'https://fin.land.naver.com/map?center=37.5-127.0&tradeTypes=B2&rentPriceMax=80';
    const { win, popstateEvents, replaceStateSpy } = createFakeWindow(initial);

    const result = await navigateFilterUrl(win, nextHref);

    expect(replaceStateSpy).toHaveBeenCalledWith(
      { idx: 0 },
      '',
      '/map?center=37.5-127.0&tradeTypes=B2&rentPriceMax=80',
    );
    expect(popstateEvents).toHaveLength(1);
    expect(result).toEqual({
      ok: true,
      strategy: 'history-popstate',
      href: nextHref,
    });
  });

  it('falls back to history.replaceState when Next.js router.replace rejects', async () => {
    const initial = 'https://fin.land.naver.com/map';
    const nextHref = 'https://fin.land.naver.com/map?realEstateTypes=A02';
    const replace = vi.fn().mockRejectedValue(new Error('router error'));
    const { win, popstateEvents, replaceStateSpy } = createFakeWindow(initial, { replace });

    const result = await navigateFilterUrl(win, nextHref);

    expect(replace).toHaveBeenCalledTimes(1);
    expect(replaceStateSpy).toHaveBeenCalledTimes(1);
    expect(popstateEvents).toHaveLength(1);
    expect(result).toEqual({
      ok: true,
      strategy: 'history-popstate',
      href: nextHref,
    });
  });

  it('falls back to history.replaceState when Next.js router.replace returns false', async () => {
    const initial = 'https://fin.land.naver.com/map';
    const nextHref = 'https://fin.land.naver.com/map?tradeTypes=B1';
    const replace = vi.fn().mockResolvedValue(false);
    const { win, popstateEvents, replaceStateSpy } = createFakeWindow(initial, { replace });

    const result = await navigateFilterUrl(win, nextHref);

    expect(replace).toHaveBeenCalledTimes(1);
    expect(replaceStateSpy).toHaveBeenCalledTimes(1);
    expect(popstateEvents).toHaveLength(1);
    expect(result).toEqual({
      ok: true,
      strategy: 'history-popstate',
      href: nextHref,
    });
  });

  it('rejects cross-origin navigation attempts', async () => {
    const initial = 'https://fin.land.naver.com/map';
    const { win, replaceStateSpy } = createFakeWindow(initial);

    const result = await navigateFilterUrl(win, 'https://evil.example/map?tradeTypes=A1');

    expect(result.ok).toBe(false);
    expect(result.strategy).toBe('none');
    expect(result.error).toMatch(/cross-origin/i);
    expect(replaceStateSpy).not.toHaveBeenCalled();
  });
});
