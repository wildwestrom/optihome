import { normalizeCommuteColorIndex } from '../geo/commutePalette';
import { DEFAULT_TRANSPORT_MODE, type TransportMode } from './commute';
import {
  type CriteriaPatch,
  FIELD_CLEAR,
  type SearchCriteria,
  setField,
} from './criteria';
import type { Deal, HousingType } from './housing';

export type CriteriaChipKind = 'housing' | 'deal' | 'budget' | 'floorSpace' | 'commute';

export interface CriteriaChip {
  readonly id: string;
  readonly kind: CriteriaChipKind;
  readonly label: string;
  readonly removePatch: CriteriaPatch;
  readonly colorIndex?: number;
}

const HOUSING_LABELS: Readonly<Record<HousingType, string>> = {
  apartment: '아파트',
  villa: '빌라',
  officetel: '오피스텔',
  house: '단독/다가구',
};

const DEAL_LABELS: Readonly<Record<Deal, string>> = {
  sale: '매매',
  jeonse: '전세',
  wolse: '월세',
};

const TRANSPORT_LABELS: Readonly<Record<TransportMode, string>> = {
  publicTransit: '대중교통',
  driving: '자동차',
  walking: '도보',
  cycling: '자전거',
};

export function formatManwon(amount: number): string {
  const rounded = Math.max(0, Math.round(amount));
  const eok = Math.floor(rounded / 10000);
  const rem = rounded % 10000;
  if (eok > 0 && rem > 0) {
    return `${eok.toLocaleString('ko-KR')}억 ${rem.toLocaleString('ko-KR')}만`;
  }
  if (eok > 0) {
    return `${eok.toLocaleString('ko-KR')}억`;
  }
  return `${rem.toLocaleString('ko-KR')}만`;
}

export function buildCriteriaChips(criteria: SearchCriteria): CriteriaChip[] {
  const chips: CriteriaChip[] = [];

  for (const housingType of criteria.housingTypes) {
    const remaining = criteria.housingTypes.filter((item) => item !== housingType);
    chips.push({
      id: `housing:${housingType}`,
      kind: 'housing',
      label: HOUSING_LABELS[housingType],
      removePatch: {
        housingTypes: remaining.length > 0 ? setField(remaining) : FIELD_CLEAR,
      },
    });
  }

  for (const deal of criteria.deals) {
    const remaining = criteria.deals.filter((item) => item !== deal);
    chips.push({
      id: `deal:${deal}`,
      kind: 'deal',
      label: DEAL_LABELS[deal],
      removePatch: {
        deals: remaining.length > 0 ? setField(remaining) : FIELD_CLEAR,
      },
    });
  }

  if (criteria.budget.maxSale !== null) {
    chips.push({
      id: 'budget:maxSale',
      kind: 'budget',
      label: `매매 ≤ ${formatManwon(criteria.budget.maxSale)}`,
      removePatch: { budget: { maxSale: FIELD_CLEAR } },
    });
  }

  if (criteria.budget.maxDeposit !== null) {
    chips.push({
      id: 'budget:maxDeposit',
      kind: 'budget',
      label: `보증금 ≤ ${formatManwon(criteria.budget.maxDeposit)}`,
      removePatch: { budget: { maxDeposit: FIELD_CLEAR } },
    });
  }

  if (criteria.budget.maxMonthlyRent !== null) {
    chips.push({
      id: 'budget:maxMonthlyRent',
      kind: 'budget',
      label: `월세 ≤ ${formatManwon(criteria.budget.maxMonthlyRent)}`,
      removePatch: { budget: { maxMonthlyRent: FIELD_CLEAR } },
    });
  }

  if (criteria.minFloorSpace !== null) {
    chips.push({
      id: 'floorSpace:min',
      kind: 'floorSpace',
      label: `전용면적 ≥ ${criteria.minFloorSpace}㎡`,
      removePatch: { minFloorSpace: FIELD_CLEAR },
    });
  }

  if (criteria.maxFloorSpace !== null) {
    chips.push({
      id: 'floorSpace:max',
      kind: 'floorSpace',
      label: `전용면적 ≤ ${criteria.maxFloorSpace}㎡`,
      removePatch: { maxFloorSpace: FIELD_CLEAR },
    });
  }

  criteria.commutes.forEach((commute, index) => {
    const modeSuffix =
      commute.transportMode !== DEFAULT_TRANSPORT_MODE
        ? ` · ${TRANSPORT_LABELS[commute.transportMode]}`
        : '';
    const priorityText = commute.priority === 'required' ? '필수' : '선호';
    chips.push({
      id: `commute:${commute.label}`,
      kind: 'commute',
      label: `${commute.label} ${commute.maxTravelMinutes}분 이내${modeSuffix} (${priorityText})`,
      colorIndex: normalizeCommuteColorIndex(index),
      removePatch: {
        commutes: { removeLabels: [commute.label] },
      },
    });
  });

  return chips;
}
