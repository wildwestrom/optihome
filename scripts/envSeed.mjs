import fs from 'node:fs';
import path from 'node:path';
import apiKeyConfig from '../src/shared/config/apiKeyConfig.json' with { type: 'json' };

export const ALLOWED_API_KEY_NAMES = Object.freeze(Object.keys(apiKeyConfig));

/**
 * Parse a .env file supporting standard, quoted, and hyphenated keys
 * (such as X-NCP-APIGW-API-KEY-ID).
 * @param {string} content
 * @returns {Record<string, string>}
 */
export function parseDotEnv(content) {
  /** @type {Record<string, string>} */
  const result = {};
  for (const rawLine of content.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith('#')) {
      continue;
    }
    const normalized = line.startsWith('export ') ? line.slice('export '.length).trim() : line;
    const eqIndex = normalized.indexOf('=');
    if (eqIndex <= 0) {
      continue;
    }
    const key = normalized.slice(0, eqIndex).trim();
    let value = normalized.slice(eqIndex + 1).trim();
    if (
      (value.startsWith('"') && value.endsWith('"')) ||
      (value.startsWith("'") && value.endsWith("'"))
    ) {
      value = value.slice(1, -1);
    }
    if (key) {
      result[key] = value;
    }
  }
  return result;
}

/**
 * Extract only the allowlisted non-empty API keys for dev-build pre-seeding.
 * @param {Record<string, string | undefined>} envMap
 * @returns {Record<string, string>}
 */
export function extractDevSeedKeys(envMap) {
  /** @type {Record<string, string>} */
  const seeded = {};
  for (const key of ALLOWED_API_KEY_NAMES) {
    const raw = envMap[key];
    if (typeof raw === 'string' && raw.trim().length > 0) {
      seeded[key] = raw.trim();
    }
  }
  return seeded;
}

/**
 * Read `.env` from rootDir (if present) and extract dev seed keys.
 * @param {string} rootDir
 * @returns {Record<string, string>}
 */
export function loadDevSeedKeysFromDisk(rootDir) {
  const envPath = path.join(rootDir, '.env');
  if (!fs.existsSync(envPath)) {
    return {};
  }
  const content = fs.readFileSync(envPath, 'utf8');
  return extractDevSeedKeys(parseDotEnv(content));
}
