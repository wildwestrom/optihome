import { describe, expect, it } from 'vitest';
import { ALLOWED_API_KEY_NAMES, extractDevSeedKeys, parseDotEnv } from './envSeed.mjs';

describe('envSeed', () => {
  it('parses standard, quoted, and hyphenated keys from .env text', () => {
    const raw = [
      '# Comment line',
      'GEMINI_API_KEY=gem-secret-123',
      'ANTHROPIC_API_KEY=ant-secret-999',
      'TRAVELTIME_APP_ID="tt-app-456"',
      "TRAVELTIME_API_KEY='tt-key-789'",
      'X-NCP-APIGW-API-KEY-ID=naver-id-abc',
      'X-NCP-APIGW-API-KEY=naver-secret-xyz',
      'LIQUID_API_KEY=liq-secret-111',
      'TYPESAFE_API_KEY=ts-secret-222',
      'UNRELATED_SECRET=must-not-leak',
      'EMPTY_KEY=',
    ].join('\n');

    const parsed = parseDotEnv(raw);
    expect(parsed['X-NCP-APIGW-API-KEY-ID']).toBe('naver-id-abc');
    expect(parsed['X-NCP-APIGW-API-KEY']).toBe('naver-secret-xyz');
    expect(parsed.TRAVELTIME_APP_ID).toBe('tt-app-456');
    expect(parsed.TRAVELTIME_API_KEY).toBe('tt-key-789');

    const seeded = extractDevSeedKeys(parsed);
    expect(seeded).toEqual({
      GEMINI_API_KEY: 'gem-secret-123',
      ANTHROPIC_API_KEY: 'ant-secret-999',
      TRAVELTIME_APP_ID: 'tt-app-456',
      TRAVELTIME_API_KEY: 'tt-key-789',
      'X-NCP-APIGW-API-KEY-ID': 'naver-id-abc',
      'X-NCP-APIGW-API-KEY': 'naver-secret-xyz',
      LIQUID_API_KEY: 'liq-secret-111',
      TYPESAFE_API_KEY: 'ts-secret-222',
    });
    expect('UNRELATED_SECRET' in seeded).toBe(false);
    expect(ALLOWED_API_KEY_NAMES).toHaveLength(8);
  });

  it('omits blank or whitespace-only values', () => {
    const seeded = extractDevSeedKeys({
      GEMINI_API_KEY: '   ',
      TRAVELTIME_APP_ID: 'app-1',
    });
    expect(seeded).toEqual({ TRAVELTIME_APP_ID: 'app-1' });
  });
});
