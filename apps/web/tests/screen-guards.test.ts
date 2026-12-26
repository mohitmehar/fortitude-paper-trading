import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative, resolve } from 'node:path';

import { describe, expect, it } from 'vitest';

/**
 * Two rules that are about *where* code and controls live, so a source scan is
 * the only honest way to hold them.
 *
 * 1. **No money arithmetic in the browser.** `apps/web/lib/server/` is the one
 *    place in the web app that may work on rupees, because it stands in for the
 *    api. A `'use client'` file that imported it would carry that arithmetic
 *    into the bundle, so this fails the build if one does.
 *
 * 2. **Rule 15:** no screen reachable from a push notification may approve,
 *    sign or widen anything. Push opens the alerts centre, the limits screen,
 *    positions, an order's trace and the daily summary. None of those may carry
 *    the slide, so a tap on a phone's lock screen can never become an approval.
 */

const ROOT = resolve(__dirname, '..');

function sourceFiles(dir: string): string[] {
  let entries: string[];
  try {
    entries = readdirSync(dir);
  } catch {
    return [];
  }
  return entries.flatMap((name) => {
    if (name === 'node_modules' || name === '.next') return [];
    const full = join(dir, name);
    if (statSync(full).isDirectory()) return sourceFiles(full);
    return /\.(ts|tsx)$/.test(name) && !/\.test\.tsx?$/.test(name) ? [full] : [];
  });
}

const isClient = (source: string) => /^\s*['"]use client['"]/m.test(source.slice(0, 400));

describe('no money arithmetic in the browser', () => {
  it('finds no client component importing lib/server', () => {
    const offences: string[] = [];
    for (const dir of ['app', 'components']) {
      for (const file of sourceFiles(join(ROOT, dir))) {
        const source = readFileSync(file, 'utf8');
        if (!isClient(source)) continue;
        if (/from\s+['"](?:@\/lib\/server|[./]+\/lib\/server)/.test(source)) {
          offences.push(relative(ROOT, file));
        }
      }
    }
    expect(offences).toEqual([]);
  });
});

/**
 * The routes a push can open, from spec 03's alert table: the alerts centre,
 * the limits screen, positions, an order's trace, the daily summary. A card
 * approval opens the card itself, which is a different screen and may slide.
 */
const PUSH_REACHABLE = [
  // "Alerts are on." opens home (`fortitude_api.pushsvc.send_test_alert`).
  'app/(app)/home',
  'app/(app)/activity',
  'app/(app)/alerts',
  'app/(app)/limits',
  'app/(app)/positions',
  'app/(app)/orders',
  'app/(app)/summary',
];

/** Anything that approves, signs or widens. */
const APPROVES = /SlideToConfirm|slide to (?:place|sign|switch|confirm|approve)/i;

describe('rule 15: a push-reachable screen approves nothing', () => {
  it('catches a violation, so the check itself is known to work', () => {
    expect(APPROVES.test('<SlideToConfirm label="Slide to sign" />')).toBe(true);
    expect(APPROVES.test('<p>Tapping an alert opens the card.</p>')).toBe(false);
  });

  it('finds no approval control on the alerts centre, limits, positions, a trace or a summary', () => {
    const offences: string[] = [];
    for (const dir of PUSH_REACHABLE) {
      for (const file of sourceFiles(join(ROOT, dir))) {
        const source = readFileSync(file, 'utf8');
        source.split('\n').forEach((line, index) => {
          const code = line.replace(/\/\/.*$/, '').replace(/^\s*\*.*$/, '');
          if (APPROVES.test(code)) offences.push(`${relative(ROOT, file)}:${index + 1}`);
        });
      }
    }
    expect(offences).toEqual([]);
  });
});
