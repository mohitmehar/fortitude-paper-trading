import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

/**
 * Kisa is meant to ship as a web app and, later, a native app that reuse the
 * same business logic. That only works if the shared packages depend on
 * nothing a browser or a server provides.
 *
 * Stating that in a comment has never stopped anyone. This test reads the
 * source and fails the build when something platform-specific appears, so the
 * boundary is checked rather than remembered.
 *
 * The rule is narrow on purpose: `@fortitude/core` and `@fortitude/schemas` are
 * pure TypeScript over data, and `apps/web` is where framework code belongs.
 * `packages/ui` is exempt, because shared React components are React by
 * definition.
 */

/** Directory names under `packages/`, which is how `sourceFiles` resolves them. */
const PACKAGES = ['core-ts', 'schemas/ts'] as const;

/** Modules that tie code to one platform. */
const FORBIDDEN_IMPORTS = [
  'react',
  'react-dom',
  'react-native',
  'next',
  'next/',
  '@supabase/',
  '@tanstack/',
  'node:',
  'fs',
  'path',
] as const;

/**
 * Globals that exist in a browser or in Node but not in both, and not in a
 * React Native JS runtime either.
 */
const FORBIDDEN_GLOBALS = [
  'window',
  'document',
  'localStorage',
  'sessionStorage',
  'navigator',
  'process.env',
  '__dirname',
] as const;

function sourceFiles(packageName: string): { path: string; body: string }[] {
  //   src -> core-ts -> packages
  const dir = join(import.meta.dirname, '..', '..', packageName, 'src');
  return readdirSync(dir)
    .filter((name) => name.endsWith('.ts') && !name.endsWith('.test.ts'))
    .map((name) => ({
      path: `${packageName}/src/${name}`,
      body: readFileSync(join(dir, name), 'utf8'),
    }));
}

/** Import specifiers, ignoring anything inside a comment or a string. */
function importsOf(body: string): string[] {
  const specifiers: string[] = [];
  const pattern = /(?:^|\n)\s*(?:import|export)[\s\S]*?from\s+['"]([^'"]+)['"]/g;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(body)) !== null) {
    if (match[1]) specifiers.push(match[1]);
  }
  return specifiers;
}

/**
 * Strip comments and string literals before looking for globals.
 *
 * Without this the check fires on prose: "the ones a position held across that
 * window would have been charged" is a comment, and "Check the window and the
 * interval" is an error message, neither of which touches `window` the global.
 *
 * Stripping strings wholesale would hide something like `globalThis["window"]`,
 * which nobody writes by accident; the import check covers the realistic way a
 * platform dependency gets in.
 */
function stripCommentsAndStrings(body: string): string {
  return body
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/(^|[^:])\/\/.*$/gm, '$1')
    .replace(/`(?:\\.|[^`\\])*`/g, '``')
    .replace(/'(?:\\.|[^'\\])*'/g, "''")
    .replace(/"(?:\\.|[^"\\])*"/g, '""');
}

describe.each(PACKAGES)('packages/%s is platform-neutral', (packageName) => {
  const files = sourceFiles(packageName);

  it('has source files to check', () => {
    expect(files.length).toBeGreaterThan(0);
  });

  it('imports nothing that ties it to a browser, a server or a framework', () => {
    const offences: string[] = [];

    for (const file of files) {
      for (const specifier of importsOf(file.body)) {
        // Relative imports within the package are fine.
        if (specifier.startsWith('.')) continue;

        const forbidden = FORBIDDEN_IMPORTS.find(
          (bad) => specifier === bad || specifier.startsWith(bad),
        );
        if (forbidden) {
          offences.push(`${file.path} imports "${specifier}"`);
        }
      }
    }

    expect(
      offences,
      `Shared packages must run unchanged in a browser and in React Native.\n` +
        `Move platform-specific code into apps/web or packages/data.\n` +
        offences.join('\n'),
    ).toEqual([]);
  });

  it('reaches for no browser- or Node-only global', () => {
    const offences: string[] = [];

    for (const file of files) {
      const code = stripCommentsAndStrings(file.body);
      for (const global of FORBIDDEN_GLOBALS) {
        // Word boundary, so `documentation` and `windowSize` are not flagged.
        const pattern = new RegExp(`\\b${global.replace('.', '\\.')}\\b`);
        if (pattern.test(code)) {
          offences.push(`${file.path} uses "${global}"`);
        }
      }
    }

    expect(offences, `Shared packages cannot assume a platform.\n${offences.join('\n')}`).toEqual(
      [],
    );
  });
});

describe('the boundary is where we think it is', () => {
  it('keeps exact money arithmetic out of the shared packages', () => {
    /**
     * The engine owns the ledger. A second implementation of fees, funding or
     * PnL in TypeScript would drift from it, and on a leveraged position drift
     * means a liquidation price that is wrong in the trader's favour until it
     * suddenly is not.
     */
    const core = sourceFiles('core-ts');
    const money = core.find((f) => f.path.endsWith('money.ts'));

    expect(money).toBeDefined();
    expect(stripCommentsAndStrings(money?.body ?? '')).not.toMatch(/\bBigInt\b|\bDecimal\b/);
  });
});
