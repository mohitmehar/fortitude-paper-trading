import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative, resolve } from 'node:path';

import ts from 'typescript';
import { describe, expect, it } from 'vitest';

/**
 * CLAUDE.md rule 9: never name the venue in user-facing copy.
 *
 * Reads every source file in the web app and the shared UI with the TypeScript
 * parser and checks only what a person could see: string literals, template
 * text and JSX text. Comments, identifiers and imports are free to say Delta,
 * since "internal code, logs and docs may". Tests are skipped.
 */

const ROOT = resolve(__dirname, '..', '..', '..');
const DIRS = ['apps/web/app', 'apps/web/components', 'apps/web/lib', 'packages/ui/src'];
const VENUE = /\bdelta\b/i;

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    if (name === 'node_modules' || name === '.next') return [];
    const full = join(dir, name);
    if (statSync(full).isDirectory()) return sourceFiles(full);
    // Declarations carry no user-facing copy, and `lib/api/schema.d.ts` is
    // generated and large enough to dominate this scan.
    const source = /\.(ts|tsx)$/.test(name) && !/\.d\.ts$/.test(name);
    return source && !/\.test\.tsx?$/.test(name) ? [full] : [];
  });
}

/** Every visible string in the source text, with its line number. */
export function visibleStrings(
  source: string,
  fileName = 'x.tsx',
): { text: string; line: number }[] {
  const file = ts.createSourceFile(
    fileName,
    source,
    ts.ScriptTarget.ES2022,
    true,
    ts.ScriptKind.TSX,
  );
  const out: { text: string; line: number }[] = [];
  const add = (node: ts.Node, text: string) =>
    out.push({ text, line: file.getLineAndCharacterOfPosition(node.getStart()).line + 1 });

  const visit = (node: ts.Node) => {
    if (ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) return;
    if (
      ts.isStringLiteral(node) ||
      ts.isNoSubstitutionTemplateLiteral(node) ||
      ts.isTemplateHead(node) ||
      ts.isTemplateMiddle(node) ||
      ts.isTemplateTail(node) ||
      ts.isJsxText(node)
    ) {
      add(node, node.text ?? '');
    }
    ts.forEachChild(node, visit);
  };
  visit(file);
  return out;
}

describe('rule 9: no venue name in user-facing copy', () => {
  it('catches a violation (the check itself works)', () => {
    expect(
      visibleStrings('const a = "Live · Delta Exchange India";').some((s) => VENUE.test(s.text)),
    ).toBe(true);
    expect(visibleStrings('const a = <p>Sent to Delta</p>;').some((s) => VENUE.test(s.text))).toBe(
      true,
    );
    expect(
      visibleStrings('// Delta is the data source\nconst delta = 1;').some((s) =>
        VENUE.test(s.text),
      ),
    ).toBe(false);
  });

  // 20s, not vitest's default 5s. This walks and reads every source file
  // under apps/web and packages/ui, so its cost grows with the repo: it was
  // already taking over 3s alone and began timing out under the parallel run
  // when the STOP screen added files. A rule 9 gate that fails on a timer
  // teaches people to re-run it rather than read it.
  it('finds no venue name in apps/web or packages/ui', { timeout: 20_000 }, () => {
    const offences: string[] = [];
    for (const dir of DIRS) {
      for (const file of sourceFiles(join(ROOT, dir))) {
        for (const s of visibleStrings(readFileSync(file, 'utf8'), file)) {
          if (VENUE.test(s.text))
            offences.push(`${relative(ROOT, file)}:${s.line}  ${s.text.trim()}`);
        }
      }
    }
    expect(offences).toEqual([]);
  });
});
