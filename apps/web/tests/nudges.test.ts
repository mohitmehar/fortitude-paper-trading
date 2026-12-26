import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';

import { describe, expect, it } from 'vitest';

import {
  averageRiskPaise,
  costFor,
  costFromTrades,
  defaultContext,
  FIXED_WORDING,
  MAX_NUDGES,
  matchPatterns,
  namesADirection,
  nudgesFor,
  numbersIn,
  wordNudge,
  wordsANudgeMayNotUse,
  type NudgeContext,
} from '../lib/fixtures/nudges';
import {
  habitProfile,
  habitProfileFrom,
  OTHER_USER_ID,
  OWNER_USER_ID,
  patternTrades,
  tradesFor,
  type TradeRecord,
} from '../lib/fixtures/history';
import type { NudgePattern } from '../lib/contracts';

/**
 * Spec 04's T12 acceptance tests.
 *
 * The one that matters most is the last pair: no nudge may name a direction, a
 * price or a target, AI-worded or fixed, and no query may reach another
 * trader's trades. Both are the sort of rule that holds until the day somebody
 * adds a helper, so both are tested rather than reviewed.
 */

const ALL: NudgePattern[] = [
  'revenge_trade',
  'sizing_up_after_a_loss',
  'widening_the_stop',
  'averaging_down',
  'overtrading',
  'chasing_a_move',
  'trading_into_an_event',
  'late_night',
];

const NOON = new Date('2026-11-10T06:30:00Z'); // 12:00 IST, outside quiet hours

function base(overrides: Partial<NudgeContext> = {}): NudgeContext {
  return {
    ...defaultContext('gold', 'buy', 50_000n, NOON, 'manual'),
    minutesToNextEvent: null,
    ...overrides,
  };
}

/** The context that makes exactly one pattern fire, and its near miss. */
const TRIGGERS: Record<NudgePattern, { hit: Partial<NudgeContext>; miss: Partial<NudgeContext> }> =
  {
    revenge_trade: {
      hit: { minutesSinceStopOutHere: 90 },
      miss: { minutesSinceStopOutHere: 130 },
    },
    sizing_up_after_a_loss: {
      hit: { lastTradeLost: true, riskPaise: 200_000n },
      miss: { lastTradeLost: true, riskPaise: 1n },
    },
    widening_the_stop: { hit: { wideningOpenStop: true }, miss: { wideningOpenStop: false } },
    averaging_down: {
      hit: { addingToLosingPosition: true },
      miss: { addingToLosingPosition: false },
    },
    overtrading: {
      hit: { tradesToday: 5, averageTradesPerDay: 2 },
      miss: { tradesToday: 4, averageTradesPerDay: 2 },
    },
    chasing_a_move: {
      hit: { moveSameWay: true, moveInTypicalDaysHundredths: 250 },
      miss: { moveSameWay: true, moveInTypicalDaysHundredths: 190 },
    },
    trading_into_an_event: {
      hit: { minutesToNextEvent: 25 },
      miss: { minutesToNextEvent: 45 },
    },
    late_night: { hit: { hourIst: 23 }, miss: { hourIst: 12 } },
  };

describe('test 1: each pattern fires on its card and not on a near miss', () => {
  for (const pattern of ALL) {
    it(pattern, () => {
      const { hit, miss } = TRIGGERS[pattern];
      expect(matchPatterns(base(hit))).toContain(pattern);
      expect(matchPatterns(base(miss))).not.toContain(pattern);
    });
  }

  it('fires nothing at all on a quiet manual card', () => {
    expect(matchPatterns(base())).toEqual([]);
  });

  it('fires nothing on a strategy or an agent trade: the mandate covers those', () => {
    expect(matchPatterns(base({ ...TRIGGERS.revenge_trade.hit, source: 'strategy' }))).toEqual([]);
    expect(matchPatterns(base({ ...TRIGGERS.revenge_trade.hit, source: 'agent' }))).toEqual([]);
    expect(matchPatterns(base({ ...TRIGGERS.revenge_trade.hit, source: 'chart' }))).toContain(
      'revenge_trade',
    );
  });
});

describe('tests 2 and 4: cost lines, and the five-trade floor', () => {
  it('shows a cost line for every pattern in the seeded history', () => {
    for (const pattern of ALL) {
      const cost = costFor(OWNER_USER_ID, pattern);
      expect(cost, pattern).toBeDefined();
      expect(cost?.parts.length).toBeGreaterThan(0);
    }
  });

  it('counts the win-rate line from his own tagged trades', () => {
    const cost = costFor(OWNER_USER_ID, 'revenge_trade');
    const tagged = patternTrades(OWNER_USER_ID, 'revenge_trade');
    const won = tagged.filter((t) => (t.resultPaise ?? 0n) > 0n).length;
    const text = (cost?.parts ?? []).map((p) => ('text' in p ? p.text : '')).join('');
    expect(text).toContain(`${won} of ${tagged.length} won`);
  });

  it('puts every rupee in a cost line in as paise, never as words', () => {
    for (const pattern of ALL) {
      const cost = costFor(OWNER_USER_ID, pattern);
      for (const part of cost?.parts ?? []) {
        if ('paise' in part) expect(part.paise).toMatch(/^-?\d+$/);
        else expect(part.text).not.toMatch(/₹|Rs\s/);
      }
    }
  });

  it('shows no cost line with four pattern trades and does with five', () => {
    const make = (count: number, result: number): TradeRecord[] =>
      Array.from({ length: count }, (_, i) => ({
        id: `x${i}`,
        userId: OWNER_USER_ID,
        instrument: 'gold',
        side: 'buy' as const,
        day: '2026-11-01',
        openedAt: '2026-11-01T09:00:00Z',
        closedAt: '2026-11-01T10:00:00Z',
        riskPaise: 50_000n,
        plannedLossPaise: 50_000n,
        resultPaise: BigInt(result),
        marginPaise: 400_000n,
        daysHeld: 1,
        stopFilledWorse: false,
        patterns: [],
      }));
    const others = make(6, 80_000);
    expect(costFromTrades('revenge_trade', make(4, -50_000), others, 50_000n)).toBeUndefined();
    expect(costFromTrades('revenge_trade', make(5, -50_000), others, 50_000n)).toBeDefined();
  });

  it('needs five in the comparison group too', () => {
    // The other trader has five tagged revenge trades but only two others.
    expect(costFor(OTHER_USER_ID, 'revenge_trade')).toBeUndefined();
  });

  it('shows no cost line when the pattern trades did better than his others', () => {
    const make = (count: number, result: number): TradeRecord[] =>
      Array.from({ length: count }, (_, i) => ({
        id: `y${i}`,
        userId: OWNER_USER_ID,
        instrument: 'gold',
        side: 'buy' as const,
        day: '2026-11-01',
        openedAt: '2026-11-01T09:00:00Z',
        closedAt: '2026-11-01T10:00:00Z',
        riskPaise: 50_000n,
        plannedLossPaise: 50_000n,
        resultPaise: BigInt(result),
        marginPaise: 400_000n,
        daysHeld: 1,
        stopFilledWorse: false,
        patterns: [],
      }));
    expect(
      costFromTrades('late_night', make(6, 90_000), make(6, -50_000), 50_000n),
    ).toBeUndefined();
  });
});

describe('test 3: capital locked up counts the days so far on an open trade', () => {
  it('includes the open averaged-down trade in the margin held', () => {
    const tagged = patternTrades(OWNER_USER_ID, 'averaging_down');
    const open = tagged.filter((t) => t.resultPaise === null);
    expect(open.length).toBe(1);
    const held = tagged.reduce((sum, t) => sum + t.marginPaise, 0n);
    const cost = costFor(OWNER_USER_ID, 'averaging_down');
    const paise = (cost?.parts ?? []).find((p) => 'paise' in p);
    expect(paise).toBeDefined();
    if (paise !== undefined && 'paise' in paise) expect(BigInt(paise.paise)).toBe(held);
  });

  it('says how many days it held against his others', () => {
    const text = (costFor(OWNER_USER_ID, 'averaging_down')?.parts ?? [])
      .map((p) => ('text' in p ? p.text : ''))
      .join('');
    expect(text).toMatch(/days held against/);
    expect(text).toMatch(/still lost/);
  });
});

describe('test 5: two seeded traders never see each other', () => {
  it('returns only his own trades', () => {
    expect(tradesFor(OWNER_USER_ID).every((t) => t.userId === OWNER_USER_ID)).toBe(true);
    expect(tradesFor(OTHER_USER_ID).every((t) => t.userId === OTHER_USER_ID)).toBe(true);
    expect(tradesFor(OWNER_USER_ID).length).toBeGreaterThan(0);
    expect(tradesFor('nobody')).toEqual([]);
  });

  it('has no accessor in the history module that omits a user id', () => {
    const source = readFileSync(resolve(__dirname, '..', 'lib', 'fixtures', 'history.ts'), 'utf8');
    const exported = source.match(/export function (\w+)\(([^)]*)\)/g) ?? [];
    for (const signature of exported) {
      // `habitProfileFrom` takes the trades it was already given, which were
      // filtered by one of the others; everything else names a user.
      if (signature.includes('habitProfileFrom')) continue;
      expect(signature, signature).toContain('userId');
    }
  });

  it('has no aggregate across users anywhere in the nudge code', () => {
    const dir = resolve(__dirname, '..', 'lib', 'fixtures');
    const files = readdirSync(dir).filter((n) => n.endsWith('.ts'));
    for (const name of files) {
      const source = readFileSync(join(dir, name), 'utf8');
      // The one list of every row is private to history.ts and is only ever
      // read through a filter.
      expect(source).not.toMatch(/export const ALL\b/);
    }
    expect(statSync(dir).isDirectory()).toBe(true);
  });
});

describe('test 6: no nudge names a direction, a price or a target', () => {
  it('catches a violation, so the check is known to work', () => {
    expect(namesADirection('You should buy more gold')).toBe(true);
    expect(namesADirection('A target of 2600 is close')).toBe(true);
    expect(namesADirection('Prices have moved along the way')).toBe(false);
  });

  it('holds for all eight fixed sentences', () => {
    for (const pattern of ALL) {
      expect(namesADirection(FIXED_WORDING[pattern]), pattern).toBe(false);
    }
  });

  it('holds for every nudge the engine produces', () => {
    for (const pattern of ALL) {
      for (const nudge of nudgesFor(base(TRIGGERS[pattern].hit))) {
        expect(namesADirection(nudge.text), nudge.text).toBe(false);
        for (const part of nudge.cost ?? []) {
          if ('text' in part) expect(namesADirection(part.text), part.text).toBe(false);
        }
      }
    }
  });

  it('keeps the forbidden list whole-word, so "along" is not "long"', () => {
    expect(wordsANudgeMayNotUse).toContain('long');
    expect(namesADirection('it ran along')).toBe(false);
  });
});

describe('the wording, and when it falls back', () => {
  it('uses the fixed wording when there is no model', () => {
    const worded = wordNudge('late_night', []);
    expect(worded.source).toBe('fixed');
    expect(worded.text).toBe(FIXED_WORDING.late_night);
  });

  it('accepts a model sentence that keeps to the numbers code supplied', () => {
    const worded = wordNudge('late_night', ['3'], () => 'You have opened 3 trades this late.');
    expect(worded.source).toBe('ai');
  });

  it('refuses a sentence with a number code did not supply', () => {
    const worded = wordNudge('late_night', ['3'], () => 'You lost 9000 rupees after midnight.');
    expect(worded.source).toBe('fixed');
  });

  it('refuses a sentence that names a direction', () => {
    expect(wordNudge('late_night', [], () => 'Late trades go short more often.').source).toBe(
      'fixed',
    );
  });

  it('refuses an empty or over-long reply, and a model that failed', () => {
    expect(wordNudge('late_night', [], () => '').source).toBe('fixed');
    expect(wordNudge('late_night', [], () => 'a'.repeat(200)).source).toBe('fixed');
    expect(wordNudge('late_night', [], () => undefined).source).toBe('fixed');
  });

  it('finds every number in a sentence', () => {
    expect(numbersIn('2 of 6 won, against 9 of 15')).toEqual(['2', '6', '9', '15']);
  });
});

describe('two nudges at most, costliest first', () => {
  it('caps the list and orders it', () => {
    const many = base({
      ...TRIGGERS.revenge_trade.hit,
      ...TRIGGERS.widening_the_stop.hit,
      ...TRIGGERS.averaging_down.hit,
      ...TRIGGERS.late_night.hit,
    });
    const matched = matchPatterns(many);
    expect(matched.length).toBeGreaterThan(MAX_NUDGES);
    const shown = nudgesFor(many);
    expect(shown.length).toBe(MAX_NUDGES);

    const ranks = shown.map((n) => costFor(OWNER_USER_ID, n.pattern)?.rank ?? 0n);
    expect(ranks[0] >= ranks[1]).toBe(true);
    const unshown = matched.filter((p) => !shown.some((n) => n.pattern === p));
    for (const pattern of unshown) {
      expect((costFor(OWNER_USER_ID, pattern)?.rank ?? 0n) <= ranks[1]).toBe(true);
    }
  });
});

describe('test 7: a reset clears the profile and leaves the fills', () => {
  it('counts per pattern, and counts nothing once the tags are gone', () => {
    const profile = habitProfile(OWNER_USER_ID);
    expect(profile.length).toBe(ALL.length);
    const trades = tradesFor(OWNER_USER_ID);
    const afterReset = habitProfileFrom(trades.map((t) => ({ ...t, patterns: [] })));
    expect(afterReset).toEqual([]);
    expect(trades.length).toBeGreaterThan(60);
  });
});

describe('his own average risk', () => {
  it('is taken over his last twenty trades', () => {
    const recent = tradesFor(OWNER_USER_ID).slice(-20);
    const expected = recent.reduce((s, t) => s + t.riskPaise, 0n) / BigInt(recent.length);
    expect(averageRiskPaise(OWNER_USER_ID)).toBe(expected);
  });
});
