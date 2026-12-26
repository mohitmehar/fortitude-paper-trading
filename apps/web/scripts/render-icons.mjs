// Renders the app icons from their SVG sources with the Playwright Chromium the
// e2e suite already installs. Run from apps/web: `node scripts/render-icons.mjs`.
// The PNGs are committed; rerun this only when an SVG changes.
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { chromium } from '@playwright/test';

const at = (name) => fileURLToPath(new URL(`../public/icons/${name}`, import.meta.url));

const OUT = [
  ['icon.svg', 'icon-192.png', 192],
  ['icon.svg', 'icon-512.png', 512],
  ['icon-maskable.svg', 'icon-maskable-512.png', 512],
  ['icon.svg', 'apple-touch-icon.png', 180],
];

const browser = await chromium.launch();
try {
  for (const [src, out, size] of OUT) {
    const svg = await readFile(at(src), 'utf8');
    const page = await browser.newPage({ viewport: { width: size, height: size } });
    await page.setContent(
      `<html><body style="margin:0">${svg.replace('width="512" height="512"', `width="${size}" height="${size}"`)}</body></html>`,
    );
    await page.screenshot({ path: at(out) });
    await page.close();
  }
} finally {
  await browser.close();
}
