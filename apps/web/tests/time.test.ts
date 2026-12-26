import { describe, expect, it } from 'vitest';

import { tradingDay, tradingDayEnd, tradingDayLabel } from '../lib/time';

/**
 * R11. The trading day starts at 00:00 UTC, which is 05:30 IST, so the cases
 * that matter are the ones either side of that line.
 */

describe('tradingDay', () => {
  it('is the UTC calendar date', () => {
    expect(tradingDay(new Date('2026-11-05T10:15:00Z'))).toBe('2026-11-05');
  });

  it('has already rolled over at 05:30 IST, which is midnight UTC', () => {
    expect(tradingDay(new Date('2026-11-05T00:00:00Z'))).toBe('2026-11-05');
  });

  it('still counts the previous day at 05:00 IST', () => {
    // 05:00 IST on 5 Nov is 23:30 UTC on 4 Nov.
    expect(tradingDay(new Date('2026-11-04T23:30:00Z'))).toBe('2026-11-04');
  });

  it('counts an IST evening as the same UTC day', () => {
    // 23:00 IST on 5 Nov is 17:30 UTC on 5 Nov.
    expect(tradingDay(new Date('2026-11-05T17:30:00Z'))).toBe('2026-11-05');
  });
});

describe('tradingDayEnd', () => {
  it('is the next midnight UTC', () => {
    expect(tradingDayEnd(new Date('2026-11-05T10:15:00Z')).toISOString()).toBe(
      '2026-11-06T00:00:00.000Z',
    );
  });

  it('is a full day away at the very start of the day', () => {
    expect(tradingDayEnd(new Date('2026-11-05T00:00:00Z')).toISOString()).toBe(
      '2026-11-06T00:00:00.000Z',
    );
  });
});

describe('tradingDayLabel', () => {
  it('says when the limit resets, in the trader clock', () => {
    expect(tradingDayLabel(new Date('2026-11-05T10:15:00Z'))).toBe('2026-11-05 (resets 05:30 IST)');
  });
});
