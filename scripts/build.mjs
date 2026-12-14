import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import react from '@vitejs/plugin-react';
import { build } from 'vite';
import { loadDevSeedKeysFromDisk } from './envSeed.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const rootDir = path.resolve(__dirname, '..');
const outDir = path.join(rootDir, 'dist');

function parseArgs(argv) {
  let mode = 'production';
  let watch = false;
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === '--mode' && argv[i + 1]) {
      mode = argv[i + 1];
      i += 1;
    } else if (arg === '--watch') {
      watch = true;
    }
  }
  return { mode, watch };
}

async function runBuild() {
  const { mode, watch } = parseArgs(process.argv.slice(2));
  const isDev = mode === 'development';
  const devSeedKeys = isDev ? loadDevSeedKeysFromDisk(rootDir) : {};
  const proxyUrl = (process.env.OPTIHOME_PROXY_URL ?? '').trim().replace(/\/+$/, '');
  if (proxyUrl) {
    let parsed;
    try {
      parsed = new URL(proxyUrl);
    } catch {
      throw new Error(`Invalid OPTIHOME_PROXY_URL: "${proxyUrl}" (expected https://...)`);
    }
    const isLocalHttp =
      parsed.protocol === 'http:' &&
      (parsed.hostname === 'localhost' || parsed.hostname === '127.0.0.1');
    if (parsed.protocol !== 'https:' && !isLocalHttp) {
      throw new Error(`OPTIHOME_PROXY_URL must use https:// (got "${proxyUrl}")`);
    }
  }

  fs.rmSync(outDir, { recursive: true, force: true });
  fs.mkdirSync(outDir, { recursive: true });

  const sharedDefine = {
    __OPTIHOME_DEV_SEED_KEYS__: JSON.stringify(devSeedKeys),
    __OPTIHOME_PROXY_URL__: JSON.stringify(proxyUrl),
    'process.env.NODE_ENV': JSON.stringify(isDev ? 'development' : 'production'),
  };

  const watchOption = watch ? {} : null;
  const sourcemap = isDev ? 'inline' : false;

  const buildBundle = ({ entry, format, fileName, name, plugins = [] }) =>
    build({
      configFile: false,
      root: rootDir,
      mode,
      publicDir: false,
      plugins,
      define: sharedDefine,
      build: {
        outDir,
        emptyOutDir: false,
        sourcemap,
        watch: watchOption,
        lib: {
          entry: path.join(rootDir, entry),
          ...(name ? { name } : {}),
          formats: [format],
          fileName: () => fileName,
        },
        rollupOptions: {
          output: {
            inlineDynamicImports: true,
          },
        },
      },
    });

  // 1. Options page + public/manifest.json
  await build({
    configFile: false,
    root: rootDir,
    base: './',
    mode,
    publicDir: path.join(rootDir, 'public'),
    plugins: [react()],
    define: sharedDefine,
    build: {
      outDir,
      emptyOutDir: false,
      sourcemap,
      watch: watchOption,
      rollupOptions: {
        input: {
          options: path.join(rootDir, 'options.html'),
        },
      },
    },
  });

  // 2. Background service worker (ES module, single file)
  await buildBundle({
    entry: 'src/background/index.ts',
    format: 'es',
    fileName: 'background.js',
  });

  // 3. Isolated content script (self-contained IIFE with React + inlined Shadow DOM CSS)
  await buildBundle({
    entry: 'src/content/index.tsx',
    format: 'iife',
    fileName: 'content.js',
    name: 'OptiHomeContent',
    plugins: [react()],
  });

  // 4. MAIN-world bridge (self-contained IIFE)
  await buildBundle({
    entry: 'src/main-world/index.ts',
    format: 'iife',
    fileName: 'main-world.js',
    name: 'OptiHomeMainWorld',
  });

  if (proxyUrl) {
    const proxyOrigin = `${new URL(proxyUrl).origin}/*`;
    const manifestPath = path.join(outDir, 'manifest.json');
    const manifest = JSON.parse(fs.readFileSync(manifestPath, 'utf8'));
    const perms = Array.isArray(manifest.host_permissions) ? manifest.host_permissions : [];
    if (!perms.includes(proxyOrigin)) {
      manifest.host_permissions = [...perms, proxyOrigin];
      fs.writeFileSync(manifestPath, `${JSON.stringify(manifest, null, 2)}\n`, 'utf8');
    }
  }

  const seededCount = Object.keys(devSeedKeys).length;
  const proxyInfo = proxyUrl ? `, proxy=${proxyUrl}` : '';
  console.log(
    `[OptiHome] MV3 build complete (${mode}${isDev ? `, ${seededCount} dev keys pre-seeded` : ''}${proxyInfo}) -> dist/`,
  );
}

runBuild().catch((err) => {
  console.error('[OptiHome] Build failed:', err);
  process.exit(1);
});
