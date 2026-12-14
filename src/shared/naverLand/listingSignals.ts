import type { Deal, HousingType } from '../domain/housing';
import type { FloorKind } from '../domain/trap';

const STRUCTURED_BASEMENT_PATTERNS = [
  /반지하/i,
  /지하\s*\d*\s*층?/i,
  /지층/i,
  /(?:^|[^A-Za-z0-9])B\d+(?:$|[\s/),층])/i,
];

const STRUCTURED_ROOFTOP_PATTERNS = [/옥탑방?/i];

const STRUCTURED_ABOVE_GROUND_PATTERNS = [
  /^\s*(?:[1-9]\d*)\s*(?:층)?(?:\s*\/\s*(?:[1-9]\d*)\s*층?)?\s*$/,
  /^\s*(?:중|고)\s*(?:층)?(?:\s*\/\s*(?:[1-9]\d*)\s*층?)?\s*$/,
];

const FREE_TEXT_BASEMENT_PATTERNS = [
  /반지하/i,
  /지층/i,
  /(?:^|[^A-Za-z0-9])B\d+\s*\/\s*\d+\s*층?/i,
  /지하\s*\d+\s*층(?![^\n,.]{0,6}(?:주차|상가|편의점|마트|헬스|피트니스|커뮤니티|창고|로비|라운지|연결))/i,
];

const FREE_TEXT_ROOFTOP_PATTERNS = [/옥탑방?/i];

const FLOOR_CLASSIFIER_TRIGGER_PATTERN =
  /반지하|지하|지층|옥탑|루프탑|(?:^|[^A-Za-z0-9])B\d+(?:$|[\s/),~층-])/i;

const SHORT_TERM_CLASSIFIER_TRIGGER_PATTERN =
  /단기|무보증|깔세|한달|개월|주\s*단위|보름/i;

const PARTIAL_UNIT_CLASSIFIER_TRIGGER_PATTERN =
  /부분|분리|쉐어|셰어|룸메|공유|share/i;

export interface TrapClassificationNeeds {
  readonly floorKind: boolean;
  readonly shortTerm: boolean;
  readonly partialUnit: boolean;
}

export interface TrapClassificationNeedsInput {
  readonly deal: Deal;
  readonly floorInfo: string | null | undefined;
  readonly isShortTermDealCode?: boolean;
  readonly leaseMonths: number | null | undefined;
  readonly rawDescription: string;
}

const SHORT_TERM_KEYWORD_PATTERNS = [
  /단기\s*임대/i,
  /단기\s*가능/i,
  /단기\s*계약/i,
  /단기\s*월세/i,
  /단기\s*거주/i,
  /(?:^|[\s,/[#(])단기(?:$|[\s,/\]#)])/i,
  /무보증/i,
  /깔세/i,
  /한달\s*살기/i,
  /개월\s*단위/i,
];

const PARTIAL_UNIT_KEYWORD_PATTERNS = [
  /부분\s*임대/i,
  /부분\s*월세/i,
  /부분\s*전세/i,
  /세대\s*분리/i,
  /분리\s*세대/i,
  /원룸\s*분리/i,
  /쉐어\s*하우스/i,
  /셰어\s*하우스/i,
  /룸\s*쉐어/i,
  /룸\s*셰어/i,
  /share\s*house/i,
  /room\s*share/i,
];

const EXPLICIT_LEASE_MONTHS_PATTERNS = [
  /(?:계약\s*기간|임대\s*기간|최소|단기)\s*(\d{1,2})\s*개월/i,
  /(\d{1,2})\s*개월\s*(?:단기|계약|임대|거주|가능|이상)/i,
];

const MAINTENANCE_TEXT_WON_PATTERN = /관리비\s*[:：]?\s*(?:월\s*)?([0-9][0-9,]{4,})\s*원/i;
const MAINTENANCE_TEXT_MANWON_PATTERN =
  /관리비\s*[:：]?\s*(?:월\s*)?(\d+(?:\.\d+)?)\s*만(?:\s*(\d+)\s*천)?\s*원?/i;

const FLOOR_SPACE_SQM_PATTERN = /(\d+(?:\.\d+)?)\s*(?:㎡|m²|m2)/i;
const FLOOR_SPACE_PYEONG_PATTERN = /(\d+(?:\.\d+)?)\s*평/i;

/**
 * Classifies a structured floor label (e.g. `12/15`, `B1/3`, `반지하/4`, `옥탑/4`, `고/20`).
 * Returns `null` when missing or ambiguous (e.g. `저/5`, `저층`), signalling that
 * free-text or classifier disambiguation may be needed.
 */
export function classifyStructuredFloorKind(
  floorInfo: string | null | undefined,
): FloorKind | null {
  const trimmed = floorInfo?.trim() ?? '';
  if (!trimmed) {
    return null;
  }
  if (STRUCTURED_BASEMENT_PATTERNS.some((pattern) => pattern.test(trimmed))) {
    return 'basement';
  }
  if (STRUCTURED_ROOFTOP_PATTERNS.some((pattern) => pattern.test(trimmed))) {
    return 'rooftop';
  }
  if (STRUCTURED_ABOVE_GROUND_PATTERNS.some((pattern) => pattern.test(trimmed))) {
    return 'standard';
  }
  return null;
}

export function classifyFloorKind(
  floorInfo: string | null | undefined,
  extraText = '',
): FloorKind {
  const structured = classifyStructuredFloorKind(floorInfo);
  if (structured !== null) {
    return structured;
  }
  const text = extraText.trim();
  if (!text) {
    return 'standard';
  }
  if (FREE_TEXT_BASEMENT_PATTERNS.some((pattern) => pattern.test(text))) {
    return 'basement';
  }
  if (FREE_TEXT_ROOFTOP_PATTERNS.some((pattern) => pattern.test(text))) {
    return 'rooftop';
  }
  return 'standard';
}

export function detectTrapClassificationNeeds(
  input: TrapClassificationNeedsInput,
): TrapClassificationNeeds {
  const text = input.rawDescription.trim();
  const structuredFloor = classifyStructuredFloorKind(input.floorInfo);
  const floorKind =
    structuredFloor === null &&
    text.length > 0 &&
    FLOOR_CLASSIFIER_TRIGGER_PATTERN.test(text);

  if (input.deal === 'sale' || text.length === 0) {
    return {
      floorKind,
      shortTerm: false,
      partialUnit: false,
    };
  }

  const isDeterministicShortTerm =
    Boolean(input.isShortTermDealCode) ||
    (input.leaseMonths != null && input.leaseMonths > 0 && input.leaseMonths < 12);

  const shortTerm =
    !isDeterministicShortTerm && SHORT_TERM_CLASSIFIER_TRIGGER_PATTERN.test(text);
  const partialUnit = PARTIAL_UNIT_CLASSIFIER_TRIGGER_PATTERN.test(text);

  return {
    floorKind,
    shortTerm,
    partialUnit,
  };
}

export function detectShortTermKeyword(text: string): boolean {
  if (!text) {
    return false;
  }
  return SHORT_TERM_KEYWORD_PATTERNS.some((pattern) => pattern.test(text));
}

export function detectPartialUnitKeyword(text: string): boolean {
  if (!text) {
    return false;
  }
  return PARTIAL_UNIT_KEYWORD_PATTERNS.some((pattern) => pattern.test(text));
}

export function parseLeaseMonths(text: string): number | null {
  if (!text) {
    return null;
  }
  for (const pattern of EXPLICIT_LEASE_MONTHS_PATTERNS) {
    const match = pattern.exec(text);
    if (match?.[1]) {
      const months = Number(match[1]);
      if (Number.isFinite(months) && months > 0 && months <= 60) {
        return Math.round(months);
      }
    }
  }
  return null;
}

/**
 * Parses a Korean real-estate price string or numeric value into manwon (10,000 KRW).
 * Examples: `"1억 5,000"` -> `15000`, `"2억"` -> `20000`, `"1,000"` -> `1000`, `500` -> `500`.
 */
export function parseKoreanPriceManwon(
  raw: string | number | null | undefined,
): number | null {
  if (raw == null) {
    return null;
  }
  if (typeof raw === 'number') {
    return Number.isFinite(raw) && raw >= 0 ? Math.round(raw) : null;
  }
  const cleaned = raw.replace(/,/g, '').replace(/원/g, '').trim();
  if (!cleaned) {
    return null;
  }

  const eokMatch = /(\d+(?:\.\d+)?)\s*억(?:\s*(\d+(?:\.\d+)?)\s*만?)?/.exec(cleaned);
  if (eokMatch?.[1]) {
    const eok = Number(eokMatch[1]);
    const rest = eokMatch[2] ? Number(eokMatch[2]) : 0;
    if (Number.isFinite(eok) && Number.isFinite(rest)) {
      return Math.round(eok * 10000 + rest);
    }
  }

  const manMatch = /^(\d+(?:\.\d+)?)\s*만?$/.exec(cleaned);
  if (manMatch?.[1]) {
    const val = Number(manMatch[1]);
    return Number.isFinite(val) && val >= 0 ? Math.round(val) : null;
  }

  const numeric = Number(cleaned);
  return Number.isFinite(numeric) && numeric >= 0 ? Math.round(numeric) : null;
}

/**
 * Normalizes a maintenance fee field (either manwon or won) or text snippet into manwon.
 * Values >= 10,000 are treated as KRW (won) and converted by dividing by 10,000.
 */
export function parseMaintenanceFeeManwon(
  raw: string | number | null | undefined,
): number | null {
  if (raw == null) {
    return null;
  }
  if (typeof raw === 'number') {
    if (!Number.isFinite(raw) || raw <= 0) {
      return null;
    }
    return raw >= 10000 ? Math.round(raw / 10000) : Math.round(raw);
  }
  const trimmed = raw.trim();
  if (!trimmed) {
    return null;
  }

  const wonMatch = MAINTENANCE_TEXT_WON_PATTERN.exec(trimmed);
  if (wonMatch?.[1]) {
    const won = Number(wonMatch[1].replace(/,/g, ''));
    if (Number.isFinite(won) && won > 0) {
      return Math.round(won / 10000);
    }
  }

  const manMatch = MAINTENANCE_TEXT_MANWON_PATTERN.exec(trimmed);
  if (manMatch?.[1]) {
    const man = Number(manMatch[1]);
    const cheon = manMatch[2] ? Number(manMatch[2]) / 10 : 0;
    if (Number.isFinite(man) && man >= 0) {
      return Math.round(man + cheon);
    }
  }

  const plainDigits = trimmed.replace(/,/g, '').replace(/만?\s*원?$/i, '').trim();
  if (/^\d+(?:\.\d+)?$/.test(plainDigits)) {
    const num = Number(plainDigits);
    if (Number.isFinite(num) && num > 0) {
      return num >= 10000 ? Math.round(num / 10000) : Math.round(num);
    }
  }

  return null;
}

export function parseFloorSpaceSqm(
  raw: string | number | null | undefined,
): number | null {
  if (raw == null) {
    return null;
  }
  if (typeof raw === 'number') {
    return Number.isFinite(raw) && raw > 0 ? Math.round(raw) : null;
  }
  const trimmed = raw.trim();
  if (!trimmed) {
    return null;
  }
  const sqmMatch = FLOOR_SPACE_SQM_PATTERN.exec(trimmed);
  if (sqmMatch?.[1]) {
    const val = Number(sqmMatch[1]);
    return Number.isFinite(val) && val > 0 ? Math.round(val) : null;
  }
  const pyeongMatch = FLOOR_SPACE_PYEONG_PATTERN.exec(trimmed);
  if (pyeongMatch?.[1]) {
    const pyeong = Number(pyeongMatch[1]);
    return Number.isFinite(pyeong) && pyeong > 0 ? Math.round(pyeong * 3.3058) : null;
  }
  const num = Number(trimmed);
  return Number.isFinite(num) && num > 0 ? Math.round(num) : null;
}

export function mapNaverHousingType(
  codeOrName: string | null | undefined,
): HousingType | null {
  if (!codeOrName) {
    return null;
  }
  const normalized = codeOrName.trim().toUpperCase();
  if (
    normalized === 'A01' ||
    normalized === 'A04' ||
    normalized === 'APT' ||
    normalized.includes('아파트')
  ) {
    return 'apartment';
  }
  if (
    normalized === 'A02' ||
    normalized === 'OPST' ||
    normalized.includes('오피스텔')
  ) {
    return 'officetel';
  }
  if (
    normalized === 'C02' ||
    normalized === 'A05' ||
    normalized === 'A06' ||
    normalized === 'A07' ||
    normalized === 'VL' ||
    normalized.includes('빌라') ||
    normalized.includes('연립') ||
    normalized.includes('다세대')
  ) {
    return 'villa';
  }
  if (
    normalized === 'C03' ||
    normalized === 'DDDGG' ||
    normalized === 'JUTE' ||
    normalized.includes('단독') ||
    normalized.includes('다가구') ||
    normalized.includes('원룸') ||
    normalized.includes('주택')
  ) {
    return 'house';
  }
  return null;
}

export function mapNaverDeal(
  codeOrName: string | null | undefined,
): { readonly deal: Deal; readonly isShortTermCode: boolean } | null {
  if (!codeOrName) {
    return null;
  }
  const normalized = codeOrName.trim().toUpperCase();
  if (normalized === 'A1' || normalized.includes('매매')) {
    return { deal: 'sale', isShortTermCode: false };
  }
  if (normalized === 'B1' || normalized.includes('전세')) {
    return { deal: 'jeonse', isShortTermCode: false };
  }
  if (normalized === 'B3' || normalized.includes('단기')) {
    return { deal: 'wolse', isShortTermCode: true };
  }
  if (normalized === 'B2' || normalized.includes('월세')) {
    return { deal: 'wolse', isShortTermCode: false };
  }
  return null;
}
