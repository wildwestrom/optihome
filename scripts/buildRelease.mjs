import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const rootDir = path.resolve(__dirname, '..');
const distDir = path.join(rootDir, 'dist');
const outZip = path.join(rootDir, 'worker', 'public', 'optihome-extension.zip');

const proxyUrl = (process.env.OPTIHOME_PROXY_URL ?? '').trim().replace(/\/+$/, '');
if (!proxyUrl) {
  console.error(
    '[OptiHome] OPTIHOME_PROXY_URL is required for release builds.\n' +
      'Example: OPTIHOME_PROXY_URL=https://optihome.<subdomain>.workers.dev npm run build:release',
  );
  process.exit(1);
}

execFileSync('node', ['scripts/build.mjs', '--mode', 'production'], {
  cwd: rootDir,
  env: { ...process.env, OPTIHOME_PROXY_URL: proxyUrl },
  stdio: 'inherit',
});

fs.mkdirSync(path.dirname(outZip), { recursive: true });
fs.rmSync(outZip, { force: true });

const stagingRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'optihome-release-'));
try {
  const folderName = 'optihome-extension';
  fs.cpSync(distDir, path.join(stagingRoot, folderName), { recursive: true });
  execFileSync('zip', ['-r', '-q', outZip, folderName], {
    cwd: stagingRoot,
    stdio: 'inherit',
  });
} finally {
  fs.rmSync(stagingRoot, { recursive: true, force: true });
}

const sizeKb = (fs.statSync(outZip).size / 1024).toFixed(1);
console.log(`[OptiHome] Packaged release zip -> worker/public/optihome-extension.zip (${sizeKb} KB)`);
