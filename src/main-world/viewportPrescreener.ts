import { isRecord } from '../shared/guards';
import {
  normalizeNaverListingPayload,
  type InterceptedListingRecord,
} from '../shared/naverLand/listingPayload';

export interface ViewportQueryPayload {
  readonly filter: Record<string, unknown>;
  readonly boundingBox: Record<string, unknown>;
  readonly precision?: number;
  readonly userChannelType?: string;
}

export interface ViewportPrescreenerOptions {
  readonly fetchFn: typeof fetch;
  readonly onBatch: (records: readonly InterceptedListingRecord[]) => void;
  readonly debounceMs?: number;
  readonly maxPages?: number;
  readonly pageSize?: number;
  readonly minPrecision?: number;
  readonly endpointUrl?: string;
}

export interface ViewportPrescreener {
  schedule(query: ViewportQueryPayload): void;
  stop(): void;
}

const DEFAULT_ENDPOINT_URL = 'https://fin.land.naver.com/front-api/v1/article/boundedArticles';
const DEFAULT_DEBOUNCE_MS = 350;
const DEFAULT_MAX_PAGES = 3;
const DEFAULT_PAGE_SIZE = 30;
const DEFAULT_MIN_PRECISION = 13;
const BACKOFF_MS = 30_000;

/**
 * Extracts a normalized viewport query (`filter` + `boundingBox`) from an XHR
 * request body sent to Naver Land's `boundedArticlesCount` or `articleClusters`.
 */
export function parseViewportQueryBody(body: unknown): ViewportQueryPayload | null {
  if (typeof body !== 'string' || !body.startsWith('{')) {
    return null;
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(body);
  } catch {
    return null;
  }
  if (!isRecord(parsed) || !isRecord(parsed.filter) || !isRecord(parsed.boundingBox)) {
    return null;
  }
  const precision =
    typeof parsed.precision === 'number' && Number.isFinite(parsed.precision)
      ? parsed.precision
      : undefined;
  const userChannelType =
    typeof parsed.userChannelType === 'string' && parsed.userChannelType.trim()
      ? parsed.userChannelType
      : 'PC';

  return {
    filter: parsed.filter,
    boundingBox: parsed.boundingBox,
    ...(precision !== undefined ? { precision } : {}),
    userChannelType,
  };
}

function querySignature(query: ViewportQueryPayload): string {
  return JSON.stringify({
    filter: query.filter,
    boundingBox: query.boundingBox,
    precision: query.precision ?? null,
  });
}

/**
 * Debounced, abortable viewport pre-screener that fetches full `boundedArticles`
 * pages (including `floorInfo`, descriptions, and maintenance fees) as the user
 * pans or zooms the map, so trap markers are greyed out or hidden immediately
 * without requiring the user to open the listing drawer first.
 */
export function createViewportPrescreener(
  options: ViewportPrescreenerOptions,
): ViewportPrescreener {
  const endpointUrl = options.endpointUrl ?? DEFAULT_ENDPOINT_URL;
  const debounceMs = options.debounceMs ?? DEFAULT_DEBOUNCE_MS;
  const maxPages = options.maxPages ?? DEFAULT_MAX_PAGES;
  const pageSize = options.pageSize ?? DEFAULT_PAGE_SIZE;
  const minPrecision = options.minPrecision ?? DEFAULT_MIN_PRECISION;

  let timerId: ReturnType<typeof setTimeout> | null = null;
  let activeController: AbortController | null = null;
  let lastCompletedSignature: string | null = null;
  let lastScheduledSignature: string | null = null;
  let cooldownUntil = 0;
  let stopped = false;

  async function runPrescreen(query: ViewportQueryPayload, signature: string): Promise<void> {
    if (stopped || Date.now() < cooldownUntil) {
      return;
    }

    activeController?.abort();
    const controller = new AbortController();
    activeController = controller;

    let seed: string | undefined;
    let lastInfo: unknown[] = [];

    try {
      for (let page = 0; page < maxPages; page += 1) {
        if (stopped || controller.signal.aborted) {
          return;
        }

        const pagingRequest: Record<string, unknown> = {
          size: pageSize,
          articleSortType: 'RANKING_DESC',
          lastInfo,
        };
        if (seed) {
          pagingRequest.seed = seed;
        }

        const response = await options.fetchFn(endpointUrl, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            Accept: 'application/json, text/plain, */*',
          },
          body: JSON.stringify({
            filter: query.filter,
            boundingBox: query.boundingBox,
            ...(query.precision !== undefined ? { precision: query.precision } : {}),
            userChannelType: query.userChannelType ?? 'PC',
            articlePagingRequest: pagingRequest,
          }),
          signal: controller.signal,
        });

        if (response.status === 429 || response.status === 403) {
          cooldownUntil = Date.now() + BACKOFF_MS;
          return;
        }
        if (!response.ok) {
          return;
        }

        const json: unknown = await response.json();
        if (stopped || controller.signal.aborted) {
          return;
        }

        const records = normalizeNaverListingPayload(json);
        if (records.length > 0) {
          try {
            options.onBatch(records);
          } catch {
            // Never let downstream callbacks disrupt pre-screening
          }
        }

        const result = isRecord(json) && isRecord(json.result) ? json.result : null;
        const hasNextPage = result?.hasNextPage === true;
        const nextSeed = typeof result?.seed === 'string' ? result.seed : undefined;
        const nextLastInfo = Array.isArray(result?.lastInfo) ? result.lastInfo : null;

        if (!hasNextPage || !nextLastInfo || nextLastInfo.length === 0) {
          break;
        }
        seed = nextSeed;
        lastInfo = nextLastInfo;
      }

      if (!stopped && !controller.signal.aborted) {
        lastCompletedSignature = signature;
      }
    } catch {
      // Ignore AbortError or transient network errors
    } finally {
      if (activeController === controller) {
        activeController = null;
      }
    }
  }

  return {
    schedule(query: ViewportQueryPayload): void {
      if (stopped || Date.now() < cooldownUntil) {
        return;
      }
      if (query.precision !== undefined && query.precision < minPrecision) {
        return;
      }
      const signature = querySignature(query);
      if (signature === lastCompletedSignature || signature === lastScheduledSignature) {
        return;
      }
      lastScheduledSignature = signature;

      if (timerId !== null) {
        clearTimeout(timerId);
      }
      timerId = setTimeout(() => {
        timerId = null;
        void runPrescreen(query, signature);
      }, debounceMs);
    },

    stop(): void {
      stopped = true;
      if (timerId !== null) {
        clearTimeout(timerId);
        timerId = null;
      }
      activeController?.abort();
      activeController = null;
    },
  };
}
