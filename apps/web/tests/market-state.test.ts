import { describe, expect, it } from 'vitest';

import { marketState } from '../lib/market-state';

/**
 * Spec 04's edge-state acceptance tests, plus rule 11's asymmetry: a stale
 * price stops a new entry and never stops a close.
 */

describe('price age (test 1)', () => {
  it('9, 11 and 31 seconds give normal, stale and paused', () => {
    expect(marketState({ priceAgeMs: 9_000, marketOpen: true }).level).toBe('normal');
    expect(marketState({ priceAgeMs: 11_000, marketOpen: true }).level).toBe('stale');
    expect(marketState({ priceAgeMs: 31_000, marketOpen: true }).level).toBe('paused');
    expect(marketState({ priceAgeMs: 61_000, marketOpen: true }).level).toBe('unreachable');
  });

  it('says how old a stale price is, in whole seconds', () => {
    expect(marketState({ priceAgeMs: 14_400, marketOpen: true }).note).toBe('Price 14 s old');
  });

  it('blocks a new entry past 30 seconds and not at 11', () => {
    expect(marketState({ priceAgeMs: 11_000, marketOpen: true }).newEntriesBlocked).toBe(false);
    expect(marketState({ priceAgeMs: 31_000, marketOpen: true }).newEntriesBlocked).toBe(true);
  });

  it('greys the figures while they cannot be trusted', () => {
    expect(marketState({ priceAgeMs: 11_000, marketOpen: true }).figuresStale).toBe(true);
    expect(marketState({ priceAgeMs: 2_000, marketOpen: true }).figuresStale).toBe(false);
  });
});

describe('rule 11: nothing blocks a close', () => {
  it('holds in every state', () => {
    const states = [
      { priceAgeMs: 0, marketOpen: true },
      { priceAgeMs: 11_000, marketOpen: true },
      { priceAgeMs: 31_000, marketOpen: true },
      { priceAgeMs: 90_000, marketOpen: true },
      { priceAgeMs: 0, marketOpen: false },
      { priceAgeMs: 0, marketOpen: true, feed: 'backup' as const },
      { priceAgeMs: 0, marketOpen: true, limitHit: 'You reached your daily loss limit.' },
      { priceAgeMs: 0, marketOpen: true, cardSecondsLeft: 0 },
    ];
    for (const input of states) {
      expect(marketState(input).closingAllowed).toBe(true);
    }
  });
});

describe('the other states, worst first', () => {
  it('a hit limit outranks everything and says when trading resumes', () => {
    const state = marketState({
      priceAgeMs: 90_000,
      marketOpen: false,
      limitHit: 'You reached your daily loss limit.',
    });
    expect(state.level).toBe('limit_hit');
    expect(state.note).toContain('05:30 IST');
    expect(state.newEntriesBlocked).toBe(true);
  });

  it('a shut market blocks new entries and carries its own sentence', () => {
    const state = marketState({
      priceAgeMs: 0,
      marketOpen: false,
      shutNote: 'US market shut. Price can jump at Monday’s open.',
    });
    expect(state.level).toBe('shut');
    expect(state.note).toBe('US market shut. Price can jump at Monday’s open.');
    expect(state.newEntriesBlocked).toBe(true);
  });

  it('the backup feed pauses trading rather than pricing a fill from it', () => {
    const state = marketState({ priceAgeMs: 0, marketOpen: true, feed: 'backup' });
    expect(state.level).toBe('backup');
    expect(state.newEntriesBlocked).toBe(true);
  });

  it('an expired card removes the slide', () => {
    const state = marketState({ priceAgeMs: 0, marketOpen: true, cardSecondsLeft: 0 });
    expect(state.level).toBe('expired');
    expect(state.note).toBe('This card expired. Build a new one.');
  });

  it('a re-priced card offers a fresh one without blocking', () => {
    const state = marketState({ priceAgeMs: 0, marketOpen: true, repriced: true });
    expect(state.level).toBe('repriced');
    expect(state.note).toBe('Price moved. New card ready.');
    expect(state.newEntriesBlocked).toBe(false);
  });

  it('a normal state says nothing at all', () => {
    expect(marketState({ priceAgeMs: 500, marketOpen: true }).note).toBeUndefined();
  });

  it('never names the venue in any of its sentences', () => {
    const notes = [
      marketState({ priceAgeMs: 31_000, marketOpen: true }).note,
      marketState({ priceAgeMs: 0, marketOpen: false }).note,
      marketState({ priceAgeMs: 0, marketOpen: true, feed: 'backup' }).note,
    ];
    for (const note of notes) {
      expect(note ?? '').not.toMatch(/delta/i);
    }
  });
});
