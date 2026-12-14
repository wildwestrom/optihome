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

  fs.rmSync(outDir, { recursive: true, force: true });
  fs.mkdirSync(outDir, { recursive: true });

  const sharedDefine = {
    __OPTIHOME_DEV_SEED_KEYS__: JSON.stringify(devSeedKeys),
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

  const seededCount = Object.keys(devSeedKeys).length;
  console.log(
    `[OptiHome] MV3 build complete (${mode}${isDev ? `, ${seededCount} dev keys pre-seeded` : ''}) -> dist/`,
  );
}

runBuild().catch((err) => {
  console.error('[OptiHome] Build failed:', err);
  process.exit(1);
});
