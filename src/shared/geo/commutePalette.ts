export interface CommuteColorToken {
  readonly id: string;
  readonly stroke: string;
  readonly fill: string;
  readonly labelBg: string;
  readonly labelText: string;
  readonly labelBorder: string;
}

export const COMMUTE_PALETTE: readonly CommuteColorToken[] = [
  {
    id: 'blue',
    stroke: '#2563eb',
    fill: '#3b82f6',
    labelBg: '#dbeafe',
    labelText: '#1e40af',
    labelBorder: '#93c5fd',
  },
  {
    id: 'violet',
    stroke: '#7c3aed',
    fill: '#8b5cf6',
    labelBg: '#ede9fe',
    labelText: '#5b21b6',
    labelBorder: '#c4b5fd',
  },
  {
    id: 'amber',
    stroke: '#d97706',
    fill: '#f59e0b',
    labelBg: '#fef3c7',
    labelText: '#92400e',
    labelBorder: '#fcd34d',
  },
  {
    id: 'rose',
    stroke: '#db2777',
    fill: '#ec4899',
    labelBg: '#fce7f3',
    labelText: '#9d174d',
    labelBorder: '#f9a8d4',
  },
  {
    id: 'teal',
    stroke: '#0d9488',
    fill: '#14b8a6',
    labelBg: '#ccfbf1',
    labelText: '#115e59',
    labelBorder: '#5eead4',
  },
] as const;

export const MAX_COMMUTE_ISOCHRONES = COMMUTE_PALETTE.length;

export function normalizeCommuteColorIndex(index: number): number {
  return (
    ((Math.trunc(index) % COMMUTE_PALETTE.length) + COMMUTE_PALETTE.length) %
    COMMUTE_PALETTE.length
  );
}

export function getCommuteColor(index: number): CommuteColorToken {
  return COMMUTE_PALETTE[normalizeCommuteColorIndex(index)]!;
}
