import {
  isNaverListingPayloadUrl,
  normalizeNaverListingPayload,
  upsertInterceptedListingRecords,
  type InterceptedListingRecord,
} from '../shared/naverLand/listingPayload';

export interface FetchInterceptorHandle {
  readonly getBufferedRecords: () => InterceptedListingRecord[];
  readonly uninstall: () => void;
}

const MAX_BUFFERED_RECORDS = 2000;

function extractRequestUrl(input: RequestInfo | URL): string {
  if (typeof input === 'string') {
    return input;
  }
  if (input instanceof URL) {
    return input.toString();
  }
  if (typeof Request !== 'undefined' && input instanceof Request) {
    return input.url;
  }
  if (input && typeof input === 'object' && 'url' in input && typeof input.url === 'string') {
    return input.url;
  }
  return '';
}

function isLikelyJsonResponse(response: Response): boolean {
  const contentType = response.headers?.get?.('content-type') ?? '';
  if (!contentType) {
    return true;
  }
  return /json|javascript/i.test(contentType) && !/html|css|image|font/i.test(contentType);
}

/**
 * Passively wraps `win.fetch` in the MAIN world to observe `fin.land.naver.com`
 * listing/complex JSON responses without issuing any extra network requests or
 * modifying the `Response` returned to the page.
 */
export function installFetchInterceptor(
  win: Window,
  onBatch: (records: readonly InterceptedListingRecord[]) => void,
): FetchInterceptorHandle {
  const originalFetch = win.fetch;
  if (typeof originalFetch !== 'function') {
    return {
      getBufferedRecords: () => [],
      uninstall: () => undefined,
    };
  }

  const buffer = new Map<string, InterceptedListingRecord>();

  const wrappedFetch: typeof win.fetch = function interceptedFetch(
    this: unknown,
    input: RequestInfo | URL,
    init?: RequestInit,
  ): Promise<Response> {
    const requestUrl = extractRequestUrl(input);
    const shouldInspect = isNaverListingPayloadUrl(requestUrl);
    const responsePromise = originalFetch.call(this, input, init);

    if (!shouldInspect) {
      return responsePromise;
    }

    void responsePromise
      .then(async (response) => {
        if (!response || !response.ok || typeof response.clone !== 'function') {
          return;
        }
        if (!isLikelyJsonResponse(response)) {
          return;
        }
        let payload: unknown;
        try {
          payload = await response.clone().json();
        } catch {
          return;
        }
        const records = normalizeNaverListingPayload(payload);
        if (records.length === 0) {
          return;
        }
        upsertInterceptedListingRecords(buffer, records, MAX_BUFFERED_RECORDS);
        try {
          onBatch(records);
        } catch {
          // Never let observer callbacks interfere with page fetches
        }
      })
      .catch(() => {
        // Ignore network/clone failures; the page handles its own fetch errors
      });

    return responsePromise;
  };

  win.fetch = wrappedFetch;

  return {
    getBufferedRecords: () => Array.from(buffer.values()),
    uninstall: () => {
      if (win.fetch === wrappedFetch) {
        win.fetch = originalFetch;
      }
    },
  };
}
