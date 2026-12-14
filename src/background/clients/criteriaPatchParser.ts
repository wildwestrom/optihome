import {
  type CommuteConstraint,
  DEFAULT_TRANSPORT_MODE,
  PRIORITIES,
  type Priority,
  TRANSPORT_MODES,
  type TransportMode,
} from '../../shared/domain/commute';
import type {
  BudgetPatch,
  CommutePatch,
  CriteriaPatch,
  FieldPatch,
} from '../../shared/domain/criteria';
import {
  DEALS,
  type Deal,
  HOUSING_TYPES,
  type HousingType,
} from '../../shared/domain/housing';
import { isRecord } from '../../shared/guards';

export class CriteriaPatchParseError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'CriteriaPatchParseError';
  }
}

function parseFieldPatch<T>(
  raw: unknown,
  fieldName: string,
  parseValue: (value: unknown) => T,
): FieldPatch<T> | undefined {
  if (raw === undefined || raw === null) {
    return undefined;
  }
  if (!isRecord(raw) || typeof raw.kind !== 'string') {
    throw new CriteriaPatchParseError(
      `Invalid patch field "${fieldName}": expected a FieldPatch object.`,
    );
  }
  if (raw.kind === 'keep') {
    return { kind: 'keep' };
  }
  if (raw.kind === 'clear') {
    return { kind: 'clear' };
  }
  if (raw.kind === 'set') {
    return { kind: 'set', value: parseValue(raw.value) };
  }
  throw new CriteriaPatchParseError(
    `Invalid FieldPatch kind "${raw.kind}" for "${fieldName}".`,
  );
}

function parseEnumList<T extends string>(
  raw: unknown,
  allowed: readonly T[],
  fieldName: string,
): T[] {
  if (!Array.isArray(raw)) {
    throw new CriteriaPatchParseError(`Invalid "${fieldName}" value: expected an array.`);
  }
  const unique: T[] = [];
  for (const item of raw) {
    if (typeof item !== 'string' || !(allowed as readonly string[]).includes(item)) {
      throw new CriteriaPatchParseError(
        `Invalid "${fieldName}" enum value: ${String(item)}.`,
      );
    }
    if (!unique.includes(item as T)) {
      unique.push(item as T);
    }
  }
  return unique;
}

function parseNonNegativeInt(raw: unknown, fieldName: string): number {
  if (typeof raw !== 'number' || !Number.isFinite(raw) || raw < 0) {
    throw new CriteriaPatchParseError(
      `Invalid "${fieldName}" value: expected a non-negative number.`,
    );
  }
  return Math.round(raw);
}

function parseBudgetPatch(raw: unknown): BudgetPatch | undefined {
  if (raw === undefined || raw === null) {
    return undefined;
  }
  if (!isRecord(raw)) {
    throw new CriteriaPatchParseError('Invalid "budget" patch: expected an object.');
  }
  const maxSale = parseFieldPatch(raw.maxSale, 'budget.maxSale', (v) =>
    parseNonNegativeInt(v, 'budget.maxSale'),
  );
  const maxDeposit = parseFieldPatch(raw.maxDeposit, 'budget.maxDeposit', (v) =>
    parseNonNegativeInt(v, 'budget.maxDeposit'),
  );
  const maxMonthlyRent = parseFieldPatch(
    raw.maxMonthlyRent,
    'budget.maxMonthlyRent',
    (v) => parseNonNegativeInt(v, 'budget.maxMonthlyRent'),
  );

  const out: {
    maxSale?: FieldPatch<number>;
    maxDeposit?: FieldPatch<number>;
    maxMonthlyRent?: FieldPatch<number>;
  } = {};
  if (maxSale !== undefined) out.maxSale = maxSale;
  if (maxDeposit !== undefined) out.maxDeposit = maxDeposit;
  if (maxMonthlyRent !== undefined) out.maxMonthlyRent = maxMonthlyRent;
  return out;
}

function parseCommuteConstraint(raw: unknown): CommuteConstraint {
  if (!isRecord(raw)) {
    throw new CriteriaPatchParseError('Invalid commute upsert entry: expected an object.');
  }
  const label = typeof raw.label === 'string' ? raw.label.trim() : '';
  if (!label) {
    throw new CriteriaPatchParseError(
      'Commute constraint label must be a non-empty string.',
    );
  }
  if (
    typeof raw.maxTravelMinutes !== 'number' ||
    !Number.isFinite(raw.maxTravelMinutes) ||
    raw.maxTravelMinutes <= 0
  ) {
    throw new CriteriaPatchParseError(
      'Commute constraint maxTravelMinutes must be a positive number.',
    );
  }
  if (
    typeof raw.priority !== 'string' ||
    !(PRIORITIES as readonly string[]).includes(raw.priority)
  ) {
    throw new CriteriaPatchParseError(
      `Invalid commute priority: ${String(raw.priority)}.`,
    );
  }

  let transportMode: TransportMode = DEFAULT_TRANSPORT_MODE;
  if (raw.transportMode !== undefined && raw.transportMode !== null) {
    if (
      typeof raw.transportMode !== 'string' ||
      !(TRANSPORT_MODES as readonly string[]).includes(raw.transportMode)
    ) {
      throw new CriteriaPatchParseError(
        `Invalid commute transportMode: ${String(raw.transportMode)}.`,
      );
    }
    transportMode = raw.transportMode as TransportMode;
  }

  return {
    label,
    maxTravelMinutes: Math.round(raw.maxTravelMinutes),
    priority: raw.priority as Priority,
    transportMode,
  };
}

function parseCommutePatch(raw: unknown): CommutePatch | undefined {
  if (raw === undefined || raw === null) {
    return undefined;
  }
  if (!isRecord(raw)) {
    throw new CriteriaPatchParseError('Invalid "commutes" patch: expected an object.');
  }

  const out: {
    clearAll?: boolean;
    removeLabels?: string[];
    upserts?: CommuteConstraint[];
  } = {};

  if (raw.clearAll !== undefined && raw.clearAll !== null) {
    if (typeof raw.clearAll !== 'boolean') {
      throw new CriteriaPatchParseError('Invalid "commutes.clearAll": expected boolean.');
    }
    out.clearAll = raw.clearAll;
  }

  if (raw.removeLabels !== undefined && raw.removeLabels !== null) {
    if (
      !Array.isArray(raw.removeLabels) ||
      !raw.removeLabels.every((v) => typeof v === 'string')
    ) {
      throw new CriteriaPatchParseError(
        'Invalid "commutes.removeLabels": expected string array.',
      );
    }
    out.removeLabels = raw.removeLabels
      .map((v) => v.trim())
      .filter((v) => v.length > 0);
  }

  if (raw.upserts !== undefined && raw.upserts !== null) {
    if (!Array.isArray(raw.upserts)) {
      throw new CriteriaPatchParseError('Invalid "commutes.upserts": expected array.');
    }
    out.upserts = raw.upserts.map(parseCommuteConstraint);
  }

  return out;
}

export function parseCriteriaPatch(raw: unknown): CriteriaPatch {
  if (raw === undefined || raw === null) {
    return {};
  }
  if (!isRecord(raw)) {
    throw new CriteriaPatchParseError('Invalid "patch" payload: expected an object.');
  }

  const housingTypes = parseFieldPatch<readonly HousingType[]>(
    raw.housingTypes,
    'housingTypes',
    (v) => parseEnumList(v, HOUSING_TYPES, 'housingTypes'),
  );
  const deals = parseFieldPatch<readonly Deal[]>(raw.deals, 'deals', (v) =>
    parseEnumList(v, DEALS, 'deals'),
  );
  const budget = parseBudgetPatch(raw.budget);
  const minFloorSpace = parseFieldPatch(raw.minFloorSpace, 'minFloorSpace', (v) =>
    parseNonNegativeInt(v, 'minFloorSpace'),
  );
  const maxFloorSpace = parseFieldPatch(raw.maxFloorSpace, 'maxFloorSpace', (v) =>
    parseNonNegativeInt(v, 'maxFloorSpace'),
  );
  const commutes = parseCommutePatch(raw.commutes);

  let hideTraps: boolean | null | undefined;
  if (raw.hideTraps !== undefined) {
    if (raw.hideTraps !== null && typeof raw.hideTraps !== 'boolean') {
      throw new CriteriaPatchParseError('Invalid "hideTraps": expected boolean or null.');
    }
    hideTraps = raw.hideTraps;
  }

  const patch: {
    housingTypes?: FieldPatch<readonly HousingType[]>;
    deals?: FieldPatch<readonly Deal[]>;
    budget?: BudgetPatch;
    minFloorSpace?: FieldPatch<number>;
    maxFloorSpace?: FieldPatch<number>;
    commutes?: CommutePatch;
    hideTraps?: boolean | null;
  } = {};

  if (housingTypes !== undefined) patch.housingTypes = housingTypes;
  if (deals !== undefined) patch.deals = deals;
  if (budget !== undefined && Object.keys(budget).length > 0) patch.budget = budget;
  if (minFloorSpace !== undefined) patch.minFloorSpace = minFloorSpace;
  if (maxFloorSpace !== undefined) patch.maxFloorSpace = maxFloorSpace;
  if (commutes !== undefined && Object.keys(commutes).length > 0) patch.commutes = commutes;
  if (hideTraps !== undefined && hideTraps !== null) patch.hideTraps = hideTraps;

  return patch;
}
