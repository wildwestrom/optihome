import { createEmptySearchCriteria, type SearchCriteria } from '../../shared/domain/criteria';
import type { BridgeClient } from '../../shared/messaging/bridgeClient';
import type { FilterNavigationStrategy } from '../../shared/messaging/protocol';
import {
  findUnappliedUrlFilters,
  serializeCriteriaToUrl,
  syncCriteriaFromUrl,
  type FilterFieldKind,
} from '../../shared/naverLand/filterUrl';
import { applyDomFilterFallback } from './domFilterFallback';

export interface NaverLandFilterControllerDeps {
  readonly getHref: () => string;
  readonly doc: Document;
  readonly bridgeClient: Pick<BridgeClient, 'navigateFilterUrl'>;
  readonly supportedUrlFilters?: readonly FilterFieldKind[];
}

export interface ApplyFilterResult {
  readonly url: string;
  readonly urlChanged: boolean;
  readonly navigationStrategy: FilterNavigationStrategy;
  readonly appliedViaUrl: readonly FilterFieldKind[];
  readonly appliedViaDom: readonly FilterFieldKind[];
  readonly failedDomFilters: readonly FilterFieldKind[];
  readonly error?: string;
}

export interface NaverLandFilterController {
  readCriteriaFromUrl(existing?: SearchCriteria): SearchCriteria;
  applyCriteria(criteria: SearchCriteria): Promise<ApplyFilterResult>;
}

function mergeUniqueFields(
  first: readonly FilterFieldKind[],
  second: readonly FilterFieldKind[],
): FilterFieldKind[] {
  const result: FilterFieldKind[] = [...first];
  for (const field of second) {
    if (!result.includes(field)) {
      result.push(field);
    }
  }
  return result;
}

export function createNaverLandFilterController(
  deps: NaverLandFilterControllerDeps,
): NaverLandFilterController {
  return {
    readCriteriaFromUrl(existing: SearchCriteria = createEmptySearchCriteria()): SearchCriteria {
      return syncCriteriaFromUrl(deps.getHref(), existing);
    },

    async applyCriteria(criteria: SearchCriteria): Promise<ApplyFilterResult> {
      const currentHref = deps.getHref();
      const serialized = serializeCriteriaToUrl(criteria, currentHref, {
        supportedUrlFilters: deps.supportedUrlFilters,
      });

      let finalHref = serialized.url;
      let navigationStrategy: FilterNavigationStrategy = 'none';
      let navigationError: string | undefined;

      if (serialized.changed) {
        const navResult = await deps.bridgeClient.navigateFilterUrl(serialized.url);
        navigationStrategy = navResult.strategy;
        finalHref = navResult.href;
        if (!navResult.ok) {
          navigationError = navResult.error;
        }
      }

      const droppedFromUrl = findUnappliedUrlFilters(
        criteria,
        finalHref,
        serialized.urlManagedFilters,
      );
      const droppedSet = new Set<FilterFieldKind>(droppedFromUrl);
      const retainedViaUrl = serialized.appliedViaUrl.filter(
        (field) => !droppedSet.has(field),
      );
      const pendingDomFallback = mergeUniqueFields(
        serialized.unrepresentedFilters,
        droppedFromUrl,
      );

      const domResult =
        pendingDomFallback.length > 0
          ? await applyDomFilterFallback(deps.doc, criteria, pendingDomFallback)
          : { applied: [], failed: [] };

      return {
        url: finalHref,
        urlChanged: serialized.changed,
        navigationStrategy,
        appliedViaUrl: retainedViaUrl,
        appliedViaDom: domResult.applied,
        failedDomFilters: domResult.failed,
        ...(navigationError ? { error: navigationError } : {}),
      };
    },
  };
}
