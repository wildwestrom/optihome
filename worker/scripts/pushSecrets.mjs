import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const workerDir = path.resolve(__dirname, '..');
const envPath = path.resolve(workerDir, '..', '.env');

// Maps .env key names to valid Cloudflare Worker secret binding names (alphanumeric + underscore).
const ENV_TO_SECRET = {
  GEMINI_API_KEY: 'GEMINI_API_KEY',
  ANTHROPIC_API_KEY: 'ANTHROPIC_API_KEY',
  TRAVELTIME_APP_ID: 'TRAVELTIME_APP_ID',
  TRAVELTIME_API_KEY: 'TRAVELTIME_API_KEY',
  'X-NCP-APIGW-API-KEY-ID': 'NAVER_NCP_API_KEY_ID',
  'X-NCP-APIGW-API-KEY': 'NAVER_NCP_API_KEY',
};

function parseDotEnv(content) {
  const result = {};
  for (const rawLine of content.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith('#')) {
      continue;
    }
    const eq = line.indexOf('=');
    if (eq <= 0) {
      continue;
    }
    const key = line.slice(0, eq).trim();
    let val = line.slice(eq + 1).trim();
    if (
      (val.startsWith('"') && val.endsWith('"')) ||
      (val.startsWith("'") && val.endsWith("'"))
    ) {
      val = val.slice(1, -1);
    }
    const secretName = ENV_TO_SECRET[key];
    if (secretName && val) {
      result[secretName] = val;
    }
  }
  return result;
}

if (!fs.existsSync(envPath)) {
  console.error(`[OptiHome] .env not found at ${envPath}`);
  process.exit(1);
}

const secrets = parseDotEnv(fs.readFileSync(envPath, 'utf8'));
const keys = Object.keys(secrets);
if (keys.length === 0) {
  console.error('[OptiHome] No recognized API keys found in .env');
  process.exit(1);
}

console.log(`[OptiHome] Pushing ${keys.length} secrets to Cloudflare Worker: ${keys.join(', ')}`);
execFileSync('npx', ['wrangler', 'secret', 'bulk'], {
  cwd: workerDir,
  input: JSON.stringify(secrets),
  stdio: ['pipe', 'inherit', 'inherit'],
});
