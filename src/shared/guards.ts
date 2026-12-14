/**
 * Runtime type guard checking whether a value is a non-null plain object record
 * (excluding arrays).
 */
export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}
