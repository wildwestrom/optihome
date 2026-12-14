import type { Listing } from '../domain/budget';
import type { Deal, HousingType } from '../domain/housing';
import type { FloorKind } from '../domain/trap';
import type { GeoPoint } from '../geo/isochrone';
import { isRecord } from '../guards';
import {
  classifyFloorKind,
  classifyStructuredFloorKind,
  detectPartialUnitKeyword,
  detectShortTermKeyword,
  mapNaverDeal,
  mapNaverHousingType,
  parseFloorSpaceSqm,
  parseKoreanPriceManwon,
  parseLeaseMonths,
  parseMaintenanceFeeManwon,
} from './listingSignals';

export type ListingRecordSource = 'fetch' | 'dom';

/**
 * Normalized listing payload + trap-signal record extracted either passively from
 * `fin.land.naver.com` `fetch` responses or via DOM fallback parsing.
 */
export interface InterceptedListingRecord {
  readonly articleId: string;
  readonly complexId: string | null;
  readonly complexName: string | null;
  readonly title: string | null;
  readonly coordinates: GeoPoint | null;
  readonly listing: Listing;
  readonly floorKind: FloorKind;
  readonly floorInfo: string | null;
  readonly maintenanceFeeManwon: number | null;
  readonly isShortTermDealCode?: boolean;
  readonly hasShortTermKeyword: boolean;
  readonly hasPartialUnitKeyword: boolean;
  readonly rawDescription: string;
  readonly source: ListingRecordSource;
}

interface ParentContext {
  readonly complexId: string | null;
  readonly complexName: string | null;
  readonly coordinates: GeoPoint | null;
  readonly housingType: HousingType | null;
}

const EMPTY_CONTEXT: ParentContext = {
  complexId: null,
  complexName: null,
  coordinates: null,
  housingType: null,
};

const NAVER_LAND_HOSTS = new Set([
  'fin.land.naver.com',
  'new.land.naver.com',
  'm.land.naver.com',
]);

const LISTING_API_PATH_PATTERN =
  /\/(?:front-api|api)\/.*(?:article|complex|listing|cluster|marker|bounded)/i;

export function isNaverListingPayloadUrl(url: string): boolean {
  if (!url) {
    return false;
  }
  try {
    const parsed = new URL(url, 'https://fin.land.naver.com');
    if (!NAVER_LAND_HOSTS.has(parsed.hostname)) {
      return false;
    }
    return LISTING_API_PATH_PATTERN.test(parsed.pathname);
  } catch {
    return false;
  }
}

function readStringField(
  obj: Record<string, unknown>,
  keys: readonly string[],
): string | null {
  for (const key of keys) {
    const val = obj[key];
    if (typeof val === 'string' && val.trim().length > 0) {
      return val.trim();
    }
    if (typeof val === 'number' && Number.isFinite(val)) {
      return String(val);
    }
  }
  return null;
}

function readRawField(
  obj: Record<string, unknown>,
  keys: readonly string[],
): string | number | null {
  for (const key of keys) {
    const val = obj[key];
    if (typeof val === 'number' && Number.isFinite(val)) {
      return val;
    }
    if (typeof val === 'string' && val.trim().length > 0) {
      return val.trim();
    }
  }
  return null;
}

function parseFiniteCoord(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) {
    return value;
  }
  if (typeof value === 'string' && value.trim().length > 0) {
    const parsed = Number(value.trim());
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}

function extractCoordinates(obj: Record<string, unknown>): GeoPoint | null {
  const directLat = parseFiniteCoord(
    obj.latitude ?? obj.lat ?? obj.yCoordinate ?? obj.y ?? obj.complexLatitude,
  );
  const directLng = parseFiniteCoord(
    obj.longitude ?? obj.lng ?? obj.xCoordinate ?? obj.x ?? obj.complexLongitude,
  );
  if (
    directLat !== null &&
    directLng !== null &&
    directLat >= -90 &&
    directLat <= 90 &&
    directLng >= -180 &&
    directLng <= 180 &&
    (directLat !== 0 || directLng !== 0)
  ) {
    return { lat: directLat, lng: directLng };
  }

  for (const nestedKey of [
    'coordinates',
    'coordinate',
    'latLng',
    'location',
    'complexCoordinate',
    'address',
  ]) {
    const nested = obj[nestedKey];
    if (isRecord(nested)) {
      const found = extractCoordinates(nested);
      if (found) {
        return found;
      }
    }
  }
  return null;
}

function extractTags(obj: Record<string, unknown>): string[] {
  const result: string[] = [];
  for (const key of ['tagList', 'tags', 'articleTagList', 'featureTags']) {
    const raw = obj[key];
    if (Array.isArray(raw)) {
      for (const item of raw) {
        if (typeof item === 'string' && item.trim()) {
          result.push(item.trim());
        } else if (isRecord(item)) {
          const label = readStringField(item, ['name', 'tagName', 'label']);
          if (label) {
            result.push(label);
          }
        }
      }
    }
  }
  return result;
}

function toLocationId(complexId: string | null, articleId: string): number {
  const candidate = complexId ?? articleId;
  const digits = candidate.replace(/\D/g, '');
  if (digits.length > 0) {
    const parsed = Number(digits.slice(-12));
    if (Number.isSafeInteger(parsed) && parsed > 0) {
      return parsed;
    }
  }
  let hash = 0;
  for (let i = 0; i < candidate.length; i += 1) {
    hash = (hash * 31 + candidate.charCodeAt(i)) >>> 0;
  }
  return hash || 1;
}

function mergeArticleDetailSubObjects(obj: Record<string, unknown>): Record<string, unknown> {
  const subKeys = [
    'articleDetail',
    'articlePrice',
    'articleSpace',
    'articleAddition',
    'articleBasicInfo',
    'priceInfo',
    'spaceInfo',
    'spaceInfoDto',
    'floorDetailInfo',
  ];
  let hasSub = false;
  for (const key of subKeys) {
    if (isRecord(obj[key])) {
      hasSub = true;
      break;
    }
  }
  if (!hasSub) {
    return obj;
  }

  const merged: Record<string, unknown> = { ...obj };
  const mergeRecordFields = (sub: Record<string, unknown>): void => {
    for (const [k, v] of Object.entries(sub)) {
      if (merged[k] === undefined && v !== undefined) {
        merged[k] = v;
      }
    }
  };
  for (const key of subKeys) {
    const sub = obj[key];
    if (isRecord(sub)) {
      mergeRecordFields(sub);
      if (key === 'articleDetail' && isRecord(sub.floorDetailInfo)) {
        mergeRecordFields(sub.floorDetailInfo);
      }
    }
  }
  return merged;
}

function parseWonOrManwonPrice(raw: string | number | null | undefined): number | null {
  if (raw == null) {
    return null;
  }
  if (typeof raw === 'number') {
    if (!Number.isFinite(raw) || raw < 0) {
      return null;
    }
    return raw === 0 ? 0 : Math.round(raw / 10000);
  }
  return parseKoreanPriceManwon(raw);
}

function tryNormalizeArticleObject(
  rawObj: Record<string, unknown>,
  context: ParentContext,
): InterceptedListingRecord | null {
  const obj = mergeArticleDetailSubObjects(rawObj);

  const articleId = readStringField(obj, ['articleNumber', 'articleNo', 'atclNo', 'articleId']);
  if (!articleId) {
    return null;
  }

  const dealMapping =
    mapNaverDeal(
      readStringField(obj, [
        'tradeType',
        'tradeTypeCode',
        'tradTpCd',
        'tradeTypeName',
        'tradTpNm',
        'dealType',
      ]),
    ) ?? null;

  const priceInfo = isRecord(rawObj.priceInfo) ? rawObj.priceInfo : null;
  const rawAmount = priceInfo
    ? readRawField(priceInfo, ['warrantyPrice', 'dealPrice', 'warrantPrice', 'deposit'])
    : readRawField(obj, [
        'dealOrWarrantPrc',
        'warrantPrice',
        'warrantyPrice',
        'dealPrice',
        'deposit',
        'prc',
        'price',
        'hanPrc',
      ]);
  const rawRent = priceInfo
    ? readRawField(priceInfo, ['rentPrice', 'rentPrc', 'monthlyRent'])
    : readRawField(obj, ['rentPrc', 'rentPrice', 'monthlyRent']);

  if (!dealMapping && rawAmount === null) {
    return null;
  }

  const deal: Deal = dealMapping?.deal ?? (rawRent !== null ? 'wolse' : 'sale');
  const effectiveRawAmount =
    priceInfo && deal === 'sale'
      ? (readRawField(priceInfo, ['dealPrice', 'warrantyPrice']) ?? rawAmount)
      : rawAmount;
  const amountManwon =
    (priceInfo
      ? parseWonOrManwonPrice(effectiveRawAmount)
      : parseKoreanPriceManwon(effectiveRawAmount)) ?? 0;
  const monthlyRentManwon =
    deal === 'wolse'
      ? ((priceInfo ? parseWonOrManwonPrice(rawRent) : parseKoreanPriceManwon(rawRent)) ?? 0)
      : 0;

  const housingType: HousingType =
    mapNaverHousingType(
      readStringField(obj, [
        'realEstateType',
        'realEstateTypeCode',
        'rletTpCd',
        'realEstateTypeName',
        'rletTpNm',
        'housingType',
      ]),
    ) ??
    context.housingType ??
    'apartment';

  const complexId =
    readStringField(obj, ['complexNo', 'hscpNo', 'complexNumber', 'complexId']) ??
    context.complexId;

  const complexName =
    readStringField(obj, ['complexName', 'hscpNm', 'buildingName', 'bildNm', 'articleName', 'atclNm']) ??
    context.complexName;

  const title = readStringField(obj, ['articleName', 'atclNm', 'title', 'buildingName']) ?? complexName;

  const coordinates = extractCoordinates(obj) ?? context.coordinates;

  const floorSpace = parseFloorSpaceSqm(
    readRawField(obj, [
      'area2',
      'spc2',
      'exclusiveArea',
      'exclusiveSpace',
      'area1',
      'spc1',
      'supplyArea',
      'supplySpace',
    ]),
  );

  const floorInfo = readStringField(obj, [
    'floorInfo',
    'flrInfo',
    'targetFloor',
    'floor',
    'correspondingFloorCount',
  ]);

  const descParts = [
    readStringField(obj, ['articleFeatureDescription', 'articleFeatureDesc', 'atclFetrDesc']),
    readStringField(obj, ['detailDescription', 'description', 'articleDesc']),
    readStringField(obj, ['articleName', 'atclNm']),
    readStringField(obj, ['tradeTypeName', 'tradTpNm']),
    ...extractTags(obj),
  ].filter((part): part is string => Boolean(part));

  const rawDescription = descParts.join(' ');

  const floorKind = classifyFloorKind(floorInfo, rawDescription);

  const explicitMaintenance = readRawField(obj, [
    'managementFeeAmount',
    'etcFeeAmount',
    'maintenanceCost',
    'managementFee',
    'manageCost',
    'monthlyManagementCost',
    'maintenanceFee',
  ]);
  const maintenanceFeeManwon =
    parseMaintenanceFeeManwon(explicitMaintenance) ??
    parseMaintenanceFeeManwon(rawDescription);

  const explicitLeaseMonths = readRawField(obj, [
    'leaseMonths',
    'contractPeriodMonths',
    'minLeaseMonths',
  ]);
  const parsedExplicitMonths =
    typeof explicitLeaseMonths === 'number'
      ? Math.round(explicitLeaseMonths)
      : typeof explicitLeaseMonths === 'string' && /^\d+$/.test(explicitLeaseMonths)
        ? Number(explicitLeaseMonths)
        : null;
  const leaseMonths =
    parsedExplicitMonths !== null && parsedExplicitMonths > 0
      ? parsedExplicitMonths
      : parseLeaseMonths(rawDescription);

  const isShortTermDealCode = Boolean(dealMapping?.isShortTermCode);
  const hasShortTermKeyword =
    isShortTermDealCode || detectShortTermKeyword(rawDescription);
  const hasPartialUnitKeyword = detectPartialUnitKeyword(rawDescription);

  const listing: Listing = {
    housingType,
    deal,
    amountManwon,
    monthlyRentManwon,
    floorSpace,
    locationId: toLocationId(complexId, articleId),
    leaseMonths,
    peerMedianEffective240: null,
  };

  return {
    articleId,
    complexId,
    complexName,
    title,
    coordinates,
    listing,
    floorKind,
    floorInfo,
    maintenanceFeeManwon,
    isShortTermDealCode,
    hasShortTermKeyword,
    hasPartialUnitKeyword,
    rawDescription,
    source: 'fetch',
  };
}

function deriveChildContext(obj: Record<string, unknown>, parent: ParentContext): ParentContext {
  const complexId =
    readStringField(obj, ['complexNo', 'hscpNo', 'complexNumber', 'complexId']) ??
    parent.complexId;
  const complexName =
    readStringField(obj, ['complexName', 'hscpNm']) ?? parent.complexName;
  const coordinates = extractCoordinates(obj) ?? parent.coordinates;
  const housingType =
    mapNaverHousingType(
      readStringField(obj, ['realEstateTypeCode', 'rletTpCd', 'realEstateTypeName']),
    ) ?? parent.housingType;

  return { complexId, complexName, coordinates, housingType };
}

function mergeRecords(
  existing: InterceptedListingRecord,
  incoming: InterceptedListingRecord,
): InterceptedListingRecord {
  const mergedDescription =
    incoming.rawDescription.length >= existing.rawDescription.length
      ? incoming.rawDescription
      : existing.rawDescription;

  const incomingStructured = classifyStructuredFloorKind(incoming.floorInfo);
  const existingStructured = classifyStructuredFloorKind(existing.floorInfo);
  const mergedFloorInfo =
    incomingStructured !== null
      ? incoming.floorInfo
      : existingStructured !== null
        ? existing.floorInfo
        : (incoming.floorInfo ?? existing.floorInfo);
  const structuredFloorKind = incomingStructured ?? existingStructured;
  const mergedFloorKind =
    structuredFloorKind ??
    (incoming.floorKind !== 'standard' ? incoming.floorKind : existing.floorKind);

  return {
    articleId: existing.articleId,
    complexId: incoming.complexId ?? existing.complexId,
    complexName: incoming.complexName ?? existing.complexName,
    title: incoming.title ?? existing.title,
    coordinates: incoming.coordinates ?? existing.coordinates,
    listing: {
      housingType: incoming.listing.housingType ?? existing.listing.housingType,
      deal: incoming.listing.deal,
      amountManwon: incoming.listing.amountManwon || existing.listing.amountManwon,
      monthlyRentManwon:
        incoming.listing.monthlyRentManwon || existing.listing.monthlyRentManwon,
      floorSpace: incoming.listing.floorSpace ?? existing.listing.floorSpace,
      locationId: incoming.listing.locationId || existing.listing.locationId,
      leaseMonths: incoming.listing.leaseMonths ?? existing.listing.leaseMonths ?? null,
      peerMedianEffective240:
        incoming.listing.peerMedianEffective240 ??
        existing.listing.peerMedianEffective240 ??
        null,
    },
    floorKind: mergedFloorKind,
    floorInfo: mergedFloorInfo,
    maintenanceFeeManwon:
      incoming.maintenanceFeeManwon ?? existing.maintenanceFeeManwon,
    isShortTermDealCode:
      Boolean(incoming.isShortTermDealCode) || Boolean(existing.isShortTermDealCode),
    hasShortTermKeyword:
      incoming.hasShortTermKeyword || existing.hasShortTermKeyword,
    hasPartialUnitKeyword:
      incoming.hasPartialUnitKeyword || existing.hasPartialUnitKeyword,
    rawDescription: mergedDescription,
    source: existing.source === 'fetch' || incoming.source === 'fetch' ? 'fetch' : 'dom',
  };
}

/**
 * Normalizes a `fin.land.naver.com` JSON response payload into deduplicated
 * `InterceptedListingRecord` entries. Never throws on unexpected shapes.
 */
export function normalizeNaverListingPayload(
  payload: unknown,
): InterceptedListingRecord[] {
  const byArticleId = new Map<string, InterceptedListingRecord>();
  const visited = new Set<unknown>();

  function visit(node: unknown, context: ParentContext, depth: number): void {
    if (depth > 8 || node === null || typeof node !== 'object' || visited.has(node)) {
      return;
    }
    visited.add(node);

    if (Array.isArray(node)) {
      for (const item of node) {
        visit(item, context, depth + 1);
      }
      return;
    }

    if (!isRecord(node)) {
      return;
    }

    const nextContext = deriveChildContext(node, context);
    const normalized = tryNormalizeArticleObject(node, nextContext);
    if (normalized) {
      const existing = byArticleId.get(normalized.articleId);
      byArticleId.set(
        normalized.articleId,
        existing ? mergeRecords(existing, normalized) : normalized,
      );
      return;
    }

    for (const value of Object.values(node)) {
      if (value !== null && typeof value === 'object') {
        visit(value, nextContext, depth + 1);
      }
    }
  }

  visit(payload, EMPTY_CONTEXT, 0);
  return Array.from(byArticleId.values());
}

/**
 * Merges incoming listing records into a bounded `Map` keyed by `articleId`,
 * evicting the oldest entries (FIFO) when `maxSize` is exceeded.
 */
export function upsertInterceptedListingRecords(
  store: Map<string, InterceptedListingRecord>,
  records: readonly InterceptedListingRecord[],
  maxSize: number,
): void {
  for (const record of records) {
    const existing = store.get(record.articleId);
    store.set(
      record.articleId,
      existing ? mergeRecords(existing, record) : record,
    );
  }
  while (store.size > maxSize) {
    const oldestKey = store.keys().next().value;
    if (oldestKey === undefined) {
      break;
    }
    store.delete(oldestKey);
  }
}

export { mergeRecords as mergeInterceptedListingRecords };
