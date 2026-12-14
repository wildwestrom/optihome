/// <reference types="vite/client" />

import type { ApiKeyName } from './shared/config/apiKeys';

declare global {
  const __OPTIHOME_DEV_SEED_KEYS__: Partial<Record<ApiKeyName, string>>;
  const __OPTIHOME_PROXY_URL__: string;
}
