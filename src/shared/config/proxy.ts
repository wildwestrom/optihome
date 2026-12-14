export const OPTIHOME_CLIENT_HEADER = 'X-OptiHome-Client';
export const OPTIHOME_CLIENT_VALUE = 'optihome-mv3';

export function normalizeProxyBaseUrl(raw: string | undefined): string {
  if (!raw) {
    return '';
  }
  const trimmed = raw.trim().replace(/\/+$/, '');
  if (!trimmed) {
    return '';
  }
  return trimmed;
}

export function getBuildProxyUrl(): string {
  if (typeof __OPTIHOME_PROXY_URL__ === 'undefined') {
    return '';
  }
  return normalizeProxyBaseUrl(__OPTIHOME_PROXY_URL__);
}

export function buildProxyHeaders(extra: Record<string, string> = {}): Record<string, string> {
  return {
    ...extra,
    [OPTIHOME_CLIENT_HEADER]: OPTIHOME_CLIENT_VALUE,
  };
}
