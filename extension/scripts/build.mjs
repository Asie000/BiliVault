import { build as viteBuild } from 'vite';
import * as esbuild from 'esbuild';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(__dirname, '..');
const dist = path.join(root, 'dist');

fs.rmSync(dist, { recursive: true, force: true });

// 1. Build Side Panel HTML page via Vite
await viteBuild({
  root: path.join(root, 'src'),
  publicDir: false,
  base: './',
  build: {
    outDir: dist,
    emptyOutDir: false,
    target: 'chrome120',
    rollupOptions: {
      input: path.join(root, 'src', 'sidepanel.html'),
      output: { inlineDynamicImports: true },
    },
  },
  logLevel: 'warn',
});

// 2. Bundle service worker & content script as self-contained IIFE scripts
for (const entry of ['background', 'content']) {
  await esbuild.build({
    entryPoints: [path.join(root, 'src', `${entry}.ts`)],
    bundle: true,
    format: 'iife',
    target: 'chrome120',
    outfile: path.join(dist, `${entry}.js`),
  });
}

// 3. Copy manifest and icons
fs.copyFileSync(path.join(root, 'manifest.json'), path.join(dist, 'manifest.json'));
fs.cpSync(path.join(root, 'icons'), path.join(dist, 'icons'), { recursive: true });

console.log('Extension built ->', dist);
