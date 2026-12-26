import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';

import { LeverageLadder, type LadderRow } from './leverage-ladder';
import {
  availableMarginPaise,
  coverPaise,
  hundredthsToText,
  ladderFigures,
} from './leverage-ladder-math';

// Rs 20,000 of cover, Rs 500 at risk. `ladderFigures` takes the COVER rather
// than the budget: which money is available is one rule now, shared with the
// engine, and is tested on its own below.
const COVER = 2_000_000n;
const RISK = 50_000n;

describe('available margin: the one rule', () => {
  it('equity, less what other trades hold, less the 20% reserve', () => {
    // Rs 25,000 equity with Rs 4,000 in use: 25,000 - 4,000 - 5,000 = Rs 16,000.
    expect(availableMarginPaise(2_500_000n, 400_000n)).toBe(1_600_000n);
  });

  it('is not the old 80%-of-free-balance figure', () => {
    // The rule this replaced produced Rs 16,800 from the same account, and the
    // two sat on one screen as though they were the same number. This exists to
    // fail if anybody quietly puts the old one back.
    expect(availableMarginPaise(2_500_000n, 400_000n)).not.toBe(coverPaise(2_100_000n));
  });

  it('never goes below zero, however much is already committed', () => {
    expect(availableMarginPaise(2_500_000n, 2_500_000n)).toBe(0n);
    expect(availableMarginPaise(0n, 0n)).toBe(0n);
  });

  it('rounds the reserve UP, so the spare is never short', () => {
    // 20% of 1,000,001 is 200,000.2, which is held back as 200,001.
    expect(availableMarginPaise(1_000_001n, 0n)).toBe(1_000_001n - 200_001n);
  });
});

describe('ladder arithmetic', () => {
  it('5x: Rs 1,00,000 position, stop 0.50%, good day Rs 850', () => {
    const f = ladderFigures(COVER, RISK, 5);
    expect(f?.notionalPaise).toBe(10_000_000n);
    expect(f?.stopPctText).toBe('0.50');
    expect(f?.goodDayPaise).toBe(85_000n);
  });

  it('2x: stop 1.25% and a good day of Rs 340', () => {
    const f = ladderFigures(COVER, RISK, 2);
    expect(f?.stopPctText).toBe('1.25');
    expect(f?.goodDayPaise).toBe(34_000n);
  });

  it('a closer stop at higher leverage, for the same rupees', () => {
    const stops = [2, 3, 4, 5].map((l) => ladderFigures(COVER, RISK, l)!.stopHundredths);
    expect(stops).toEqual([125n, 83n, 62n, 50n]);
  });

  it('rounds the stop distance down and the good day down', () => {
    // 3x: 50000 * 10000 / 6_000_000 = 83.33 -> 83
    const f = ladderFigures(COVER, RISK, 3)!;
    expect(f.stopHundredths).toBe(83n);
    // 6,000,000 * 85 / 10,000 = 51,000 exactly; make an inexact one.
    expect(ladderFigures(1_000_001n, 1_000n, 3)!.goodDayPaise).toBe(
      (1_000_001n * 3n * 85n) / 10_000n,
    );
  });

  it('refuses what it cannot show honestly', () => {
    expect(ladderFigures(0n, RISK, 3)).toBeNull();
    expect(ladderFigures(COVER, 0n, 3)).toBeNull();
    expect(ladderFigures(COVER, RISK, 0)).toBeNull();
    // A stop that rounds to 0.00%.
    expect(ladderFigures(COVER, 1n, 5)).toBeNull();
  });

  it('formats hundredths', () => {
    expect(hundredthsToText(5n)).toBe('0.05');
    expect(hundredthsToText(125n)).toBe('1.25');
  });
});

function rowsWith(odds: LadderRow['odds']): LadderRow[] {
  return [2, 3, 4, 5].map((level) => {
    const f = ladderFigures(COVER, RISK, level)!;
    return {
      level,
      stopPctText: f.stopPctText,
      goodDayPaise: f.goodDayPaise,
      odds,
      allowed: true,
    };
  });
}

function render(rows: LadderRow[], selected: number | null = null): string {
  return renderToStaticMarkup(
    <LeverageLadder
      rows={rows}
      lossPaise={RISK}
      side="buy"
      selected={selected}
      onSelect={() => {}}
    />,
  );
}

describe('LeverageLadder', () => {
  it('lists 5x first and 2x last, as buttons', () => {
    const html = render(rowsWith({ kind: 'unknown', reason: 'not_enough_history' }));
    expect(html.indexOf('>5x<')).toBeLessThan(html.indexOf('>2x<'));
    expect(html.match(/<button/g)).toHaveLength(4);
  });

  it('shows the same rupee loss on every row, and rupees for the rest', () => {
    const html = render(rowsWith({ kind: 'unknown', reason: 'not_enough_history' }));
    expect(html.match(/₹500/g)!.length).toBeGreaterThanOrEqual(4);
    expect(html).toContain('stop 0.50% below');
    expect(html).toContain('+₹850');
    expect(html).toContain('+₹340');
  });

  it('with no history: neither bar, no count, and it says so', () => {
    const html = render(rowsWith({ kind: 'unknown', reason: 'not_enough_history' }));
    expect(html).not.toContain('data-bar="red"');
    expect(html).not.toMatch(/\d+ of \d+/);
    expect(html).toContain('Odds not known yet');
    // The green bar goes too, and this is the assertion that matters. It is
    // arithmetic rather than history, so it COULD be drawn - but a bar invites
    // a comparison down the column, and drawn alone it argues that more
    // leverage is better, which is the opposite of this screen's purpose. The
    // figure stays; the invitation to compare half the picture does not.
    expect(html).not.toContain('data-bar="green"');
    expect(html).toContain('your way pays');
  });

  it('keeps the rupee figure when the bars are gone', () => {
    const html = render(rowsWith({ kind: 'unknown', reason: 'not_enough_history' }));
    // Whatever the markup around it, the trader can still read what a good day
    // is worth at each level - that is a rupee figure and rule 1 wants it.
    expect(html).toMatch(/₹/);
  });

  it('draws neither bar while loading or when unavailable either', () => {
    for (const odds of [
      { kind: 'loading' } as const,
      { kind: 'unknown', reason: 'unavailable' } as const,
    ]) {
      const html = render(rowsWith(odds));
      expect(html).not.toContain('data-bar="red"');
      expect(html).not.toContain('data-bar="green"');
    }
  });

  it('with a real count: a red bar and the count', () => {
    const html = render(rowsWith({ kind: 'known', hits: 28, windows: 90 }));
    expect(html).toContain('data-bar="red"');
    expect(html).toContain('28 of 90');
  });

  it('marks the picked row', () => {
    const html = render(rowsWith({ kind: 'loading' }), 4);
    expect(html.match(/aria-pressed="true"/g)).toHaveLength(1);
  });

  it('carries the key, the leverage note and the still-open caveat; never amber, never the venue', () => {
    const html = render(rowsWith({ kind: 'loading' }));
    expect(html).toContain('the stop that costs the same');
    expect(html).toContain('does not change with leverage');
    expect(html).toContain('if the trade is still open');
    expect(html).toContain('dipping through the stop first');
    expect(html).not.toMatch(/delta/i);
    expect(html).not.toContain('text-amber');
  });

  it('a row that is not allowed is disabled and says why', () => {
    const rows = rowsWith({ kind: 'loading' });
    rows[3] = { ...rows[3]!, allowed: false, reason: 'Too close to a forced close.' };
    const html = render(rows);
    expect(html).toContain('disabled');
    expect(html).toContain('Too close to a forced close.');
  });
});
