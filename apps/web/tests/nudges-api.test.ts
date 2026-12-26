import { describe, expect, it } from 'vitest';

import { decodeNudgeChoice, decodeNudgeFewer, decodeNudges } from '../lib/api/decode/nudges';

/**
 * The api's nudge answers, read without trust (T12). A nudge with any part
 * that is not the api's shape is not shown at all, and a rupee inside a cost
 * line must arrive as integer paise for `<MoneyText/>` to render.
 */

const ONE = {
  pattern: 'revenge_trade',
  text: 'You opened this soon after a stop-out on the same instrument.',
  reasons: ['Your last trade on this instrument hit its stop 30 minutes ago.', 'Second.'],
  cost: [{ text: '1 of 5 won, against 4 of 6 otherwise' }],
  source: 'fixed',
  fewer: false,
  actions: ['go_ahead', 'wait_30', 'cancel'],
};

describe('decodeNudges', () => {
  it('reads the api shape into the one the nudge list draws', () => {
    const out = decodeNudges({ nudges: [ONE, { ...ONE, pattern: 'late_night', cost: null }] });
    expect(out).not.toBeNull();
    expect(out?.[0]).toMatchObject({
      pattern: 'revenge_trade',
      source: 'fixed',
      cost: [{ text: '1 of 5 won, against 4 of 6 otherwise' }],
    });
    expect(out?.[0].reasons).toHaveLength(2);
    expect(out?.[1].cost).toBeUndefined();
  });

  it('keeps a rupee part as integer paise and refuses one that is not', () => {
    const paise = { ...ONE, cost: [{ text: 'Cost you ' }, { paise: '-250000' }] };
    expect(decodeNudges({ nudges: [paise] })?.[0].cost).toEqual([
      { text: 'Cost you ' },
      { paise: '-250000' },
    ]);
    const float = { ...ONE, cost: [{ paise: '2500.50' }] };
    expect(decodeNudges({ nudges: [float] })).toBeNull();
  });

  it('shows nothing rather than half a nudge', () => {
    expect(decodeNudges({ nudges: [{ ...ONE, pattern: 'buy_the_dip' }] })).toBeNull();
    expect(decodeNudges({ nudges: [{ ...ONE, reasons: [1] }] })).toBeNull();
    expect(decodeNudges({ nudges: [{ ...ONE, text: '' }] })).toBeNull();
    expect(decodeNudges({})).toBeNull();
  });
});

describe('the nudge writes', () => {
  it('a wait has to say until when', () => {
    expect(
      decodeNudgeChoice({
        action: 'wait_30',
        held_until: '2026-11-09T04:30:00Z',
        message: 'Held.',
      }),
    ).toEqual({ action: 'wait_30', heldUntil: '2026-11-09T04:30:00Z', message: 'Held.' });
    expect(decodeNudgeChoice({ action: 'wait_30', held_until: null, message: 'Held.' })).toBeNull();
    expect(decodeNudgeChoice({ action: 'go_ahead', held_until: null, message: 'Noted.' })).toEqual({
      action: 'go_ahead',
      heldUntil: null,
      message: 'Noted.',
    });
  });

  it('a preference answer must be for the pattern asked about', () => {
    const answer = { pattern: 'late_night', fewer: true, message: 'Less often.' };
    expect(decodeNudgeFewer(answer, 'late_night')).toEqual({ fewer: true, message: 'Less often.' });
    expect(decodeNudgeFewer(answer, 'overtrading')).toBeNull();
  });
});
