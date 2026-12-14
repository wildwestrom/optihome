import { afterEach, describe, expect, it, vi } from 'vitest';
import type { InterceptedListingRecord } from '../shared/naverLand/listingPayload';
import { installFetchInterceptor } from './fetchInterceptor';

describe('MAIN-world passive fetch interceptor', () => {
  const originalFetch = window.fetch;
  let cleanup: (() => void) | undefined;

  afterEach(() => {
    cleanup?.();
    cleanup = undefined;
    window.fetch = originalFetch;
  });

  it('passively clones and normalizes listing payloads without issuing extra requests or mutating the response', async () => {
    const payload = {
      isSuccess: true,
      result: {
        list: [
          {
            articleNo: '2500999001',
            complexNo: '102378',
            complexName: '헬리오시티',
            realEstateTypeCode: 'A01',
            tradeTypeCode: 'B2',
            dealOrWarrantPrc: 2000,
            rentPrc: 150,
            area2: 84,
            floorInfo: '반지하/5',
            etcFeeAmount: 180000,
            latitude: 37.498,
            longitude: 127.107,
            articleFeatureDesc: '반지하 월세',
          },
        ],
      },
    };

    const underlyingFetch = vi.fn(async () => {
      return new Response(JSON.stringify(payload), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      });
    });
    window.fetch = underlyingFetch as unknown as typeof window.fetch;

    const batches: InterceptedListingRecord[][] = [];
    const handle = installFetchInterceptor(window, (records) => {
      batches.push([...records]);
    });
    cleanup = handle.uninstall;

    const response = await window.fetch(
      'https://fin.land.naver.com/front-api/v1/article/list?complexNo=102378',
    );

    // Caller still gets the intact, unread response body
    expect(underlyingFetch).toHaveBeenCalledTimes(1);
    const callerJson = await response.json();
    expect(callerJson).toEqual(payload);

    // Wait a microtask for the cloned response JSON parsing to settle
    await vi.waitFor(() => {
      expect(batches).toHaveLength(1);
    });

    expect(batches[0]![0]!.articleId).toBe('2500999001');
    expect(batches[0]![0]!.coordinates).toEqual({ lat: 37.498, lng: 127.107 });
    expect(batches[0]![0]!.floorKind).toBe('basement');
    expect(handle.getBufferedRecords()).toHaveLength(1);
  });

  it('ignores non-listing URLs, failed HTTP responses, and non-JSON responses', async () => {
    const underlyingFetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes('static')) {
        return new Response('console.log(1)', { status: 200, headers: { 'content-type': 'application/javascript' } });
      }
      if (url.includes('error')) {
        return new Response('{"error":true}', { status: 500, headers: { 'content-type': 'application/json' } });
      }
      return new Response('<html>ok</html>', { status: 200, headers: { 'content-type': 'text/html' } });
    });
    window.fetch = underlyingFetch as unknown as typeof window.fetch;

    const onBatch = vi.fn();
    const handle = installFetchInterceptor(window, onBatch);
    cleanup = handle.uninstall;

    await window.fetch('https://fin.land.naver.com/_next/static/chunk.js');
    await window.fetch('https://fin.land.naver.com/front-api/v1/article/list?error=1');
    await window.fetch('https://fin.land.naver.com/front-api/v1/article/list?html=1');

    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(onBatch).not.toHaveBeenCalled();
    expect(handle.getBufferedRecords()).toHaveLength(0);
  });

  it('restores original window.fetch on uninstall', () => {
    const underlyingFetch = vi.fn();
    window.fetch = underlyingFetch as unknown as typeof window.fetch;

    const handle = installFetchInterceptor(window, vi.fn());
    expect(window.fetch).not.toBe(underlyingFetch);

    handle.uninstall();
    expect(window.fetch).toBe(underlyingFetch);
  });
});
