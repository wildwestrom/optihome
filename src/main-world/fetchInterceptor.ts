import {
  isNaverListingPayloadUrl,
  normalizeNaverListingPayload,
  upsertInterceptedListingRecords,
  type InterceptedListingRecord,
} from '../shared/naverLand/listingPayload';
import {
  parseViewportQueryBody,
  type ViewportQueryPayload,
} from './viewportPrescreener';

export interface FetchInterceptorHandle {
  readonly getBufferedRecords: () => InterceptedListingRecord[];
  readonly ingestExternalRecords: (records: readonly InterceptedListingRecord[]) => void;
  readonly uninstall: () => void;
}

export interface FetchInterceptorOptions {
  readonly onViewportQuery?: (query: ViewportQueryPayload) => void;
}

const MAX_BUFFERED_RECORDS = 2000;
const VIEWPORT_TRIGGER_URL_PATTERN =
  /\/front-api\/v1\/article\/(?:boundedArticlesCount|map\/articleClusters)/i;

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

function isLikelyJsonContentType(contentType: string): boolean {
  if (!contentType) {
    return true;
  }
  return /json|javascript/i.test(contentType) && !/html|css|image|font/i.test(contentType);
}

function isLikelyJsonResponse(response: Response): boolean {
  const contentType = response.headers?.get?.('content-type') ?? '';
  return isLikelyJsonContentType(contentType);
}

/**
 * Passively wraps `win.fetch` and `win.XMLHttpRequest` in the MAIN world to
 * observe `fin.land.naver.com` listing/complex JSON responses without issuing
 * any extra network requests or modifying responses returned to the page.
 */
export function installFetchInterceptor(
  win: Window,
  onBatch: (records: readonly InterceptedListingRecord[]) => void,
  options?: FetchInterceptorOptions,
): FetchInterceptorHandle {
  const buffer = new Map<string, InterceptedListingRecord>();

  function emitRecords(records: readonly InterceptedListingRecord[]): void {
    if (records.length === 0) {
      return;
    }
    upsertInterceptedListingRecords(buffer, records, MAX_BUFFERED_RECORDS);
    try {
      onBatch(records);
    } catch {
      // Never let observer callbacks interfere with page requests
    }
  }

  function processPayload(payload: unknown): void {
    emitRecords(normalizeNaverListingPayload(payload));
  }

  const originalFetch = win.fetch;
  let wrappedFetch: typeof win.fetch | null = null;

  if (typeof originalFetch === 'function') {
    wrappedFetch = function interceptedFetch(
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
          processPayload(payload);
        })
        .catch(() => {
          // Ignore network/clone failures; the page handles its own fetch errors
        });

      return responsePromise;
    };

    win.fetch = wrappedFetch;
  }

  const XhrCtor = (win as unknown as { XMLHttpRequest?: typeof XMLHttpRequest }).XMLHttpRequest;
  const originalXhrOpen = XhrCtor?.prototype?.open;
  const originalXhrSend = XhrCtor?.prototype?.send;
  let wrappedXhrOpen: typeof XMLHttpRequest.prototype.open | null = null;
  let wrappedXhrSend: typeof XMLHttpRequest.prototype.send | null = null;

  if (XhrCtor?.prototype && typeof originalXhrOpen === 'function' && typeof originalXhrSend === 'function') {
    const trackedUrls = new WeakMap<XMLHttpRequest, string>();

    wrappedXhrOpen = function interceptedXhrOpen(
      this: XMLHttpRequest,
      method: string,
      url: string | URL,
      async?: boolean,
      username?: string | null,
      password?: string | null,
    ): void {
      const urlStr = typeof url === 'string' ? url : url.toString();
      if (isNaverListingPayloadUrl(urlStr)) {
        trackedUrls.set(this, urlStr);
      } else {
        trackedUrls.delete(this);
      }
      if (arguments.length <= 2) {
        return originalXhrOpen.call(this, method, url, true);
      }
      return originalXhrOpen.call(this, method, url, async ?? true, username, password);
    } as typeof XMLHttpRequest.prototype.open;

    wrappedXhrSend = function interceptedXhrSend(
      this: XMLHttpRequest,
      body?: Document | XMLHttpRequestBodyInit | null,
    ): void {
      const xhr = this;
      const viewportQuery =
        options?.onViewportQuery ? parseViewportQueryBody(body) : null;
      xhr.addEventListener(
        'load',
        () => {
          try {
            const url = trackedUrls.get(xhr) || xhr.responseURL || '';
            if (!isNaverListingPayloadUrl(url)) {
              return;
            }
            if (xhr.status < 200 || xhr.status >= 300) {
              return;
            }
            if (viewportQuery && VIEWPORT_TRIGGER_URL_PATTERN.test(url)) {
              try {
                options?.onViewportQuery?.(viewportQuery);
              } catch {
                // Ignore viewport observer failures
              }
            }
            const contentType =
              typeof xhr.getResponseHeader === 'function'
                ? (xhr.getResponseHeader('content-type') ?? '')
                : '';
            if (!isLikelyJsonContentType(contentType)) {
              return;
            }
            let payload: unknown;
            if (xhr.responseType === 'json') {
              payload = xhr.response;
            } else if (xhr.responseType === '' || xhr.responseType === 'text') {
              if (!xhr.responseText) {
                return;
              }
              payload = JSON.parse(xhr.responseText);
            } else {
              return;
            }
            processPayload(payload);
          } catch {
            // Ignore non-JSON or inaccessible XHR responses
          }
        },
        { once: true },
      );
      return originalXhrSend.call(this, body);
    };

    XhrCtor.prototype.open = wrappedXhrOpen;
    XhrCtor.prototype.send = wrappedXhrSend;
  }

  return {
    getBufferedRecords: () => Array.from(buffer.values()),
    ingestExternalRecords: emitRecords,
    uninstall: () => {
      if (wrappedFetch && win.fetch === wrappedFetch) {
        win.fetch = originalFetch;
      }
      if (XhrCtor?.prototype) {
        if (wrappedXhrOpen && originalXhrOpen && XhrCtor.prototype.open === wrappedXhrOpen) {
          XhrCtor.prototype.open = originalXhrOpen;
        }
        if (wrappedXhrSend && originalXhrSend && XhrCtor.prototype.send === wrappedXhrSend) {
          XhrCtor.prototype.send = originalXhrSend;
        }
      }
    },
  };
}
