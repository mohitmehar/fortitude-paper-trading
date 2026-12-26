import { describe, expect, it } from 'vitest';
import {
  annualisedFundingPercent,
  fundingCountBetween,
  fundingPayer,
  fundingTimesBetween,
  lastFundingAtOrBefore,
  nextFundingAfter,
  type FundingSchedule,
} from './funding';

/** The common case: every eight hours at 00:00, 08:00 and 16:00 UTC. */
const EIGHT_HOURLY: FundingSchedule = { intervalHours: 8, offsetHours: 0 };
const at = (iso: string) => new Date(iso);

describe('nextFundingAfter', () => {
  it('finds the next settlement in the day', () => {
    expect(nextFundingAfter(at('2026-10-26T03:00:00Z'), EIGHT_HOURLY).toISOString()).toBe(
      '2026-10-26T08:00:00.000Z',
    );
  });

  it('rolls into the next day', () => {
    expect(nextFundingAfter(at('2026-10-26T17:00:00Z'), EIGHT_HOURLY).toISOString()).toBe(
      '2026-10-27T00:00:00.000Z',
    );
  });

  it('is strictly after, so standing on a settlement gives the following one', () => {
    // The one at 08:00 has just happened; the question is what comes next.
    expect(nextFundingAfter(at('2026-10-26T08:00:00Z'), EIGHT_HOURLY).toISOString()).toBe(
      '2026-10-26T16:00:00.000Z',
    );
  });

  it('honours an offset schedule', () => {
    // Six-hourly from 02:00: 02, 08, 14, 20.
    const schedule: FundingSchedule = { intervalHours: 6, offsetHours: 2 };
    expect(nextFundingAfter(at('2026-10-26T03:00:00Z'), schedule).toISOString()).toBe(
      '2026-10-26T08:00:00.000Z',
    );
    expect(nextFundingAfter(at('2026-10-26T21:00:00Z'), schedule).toISOString()).toBe(
      '2026-10-27T02:00:00.000Z',
    );
  });
});

describe('lastFundingAtOrBefore', () => {
  it('includes a settlement happening exactly now', () => {
    expect(lastFundingAtOrBefore(at('2026-10-26T08:00:00Z'), EIGHT_HOURLY).toISOString()).toBe(
      '2026-10-26T08:00:00.000Z',
    );
  });

  it('otherwise looks back', () => {
    expect(lastFundingAtOrBefore(at('2026-10-26T07:59:00Z'), EIGHT_HOURLY).toISOString()).toBe(
      '2026-10-26T00:00:00.000Z',
    );
  });
});

describe('fundingTimesBetween', () => {
  it('charges three settlements over a full day', () => {
    const times = fundingTimesBetween(
      at('2026-10-26T00:00:00Z'),
      at('2026-10-27T00:00:00Z'),
      EIGHT_HOURLY,
    );
    expect(times.map((t) => t.toISOString())).toEqual([
      '2026-10-26T08:00:00.000Z',
      '2026-10-26T16:00:00.000Z',
      '2026-10-27T00:00:00.000Z',
    ]);
  });

  it('is half-open: opening on a settlement misses it, closing on one pays it', () => {
    // Opened exactly at 08:00, closed exactly at 16:00 -> one charge, not two.
    const times = fundingTimesBetween(
      at('2026-10-26T08:00:00Z'),
      at('2026-10-26T16:00:00Z'),
      EIGHT_HOURLY,
    );
    expect(times).toHaveLength(1);
    expect(times[0]?.toISOString()).toBe('2026-10-26T16:00:00.000Z');
  });

  it('charges nothing for a position held inside one interval', () => {
    expect(
      fundingTimesBetween(at('2026-10-26T09:00:00Z'), at('2026-10-26T15:00:00Z'), EIGHT_HOURLY),
    ).toEqual([]);
  });

  it('returns nothing when the window is empty or backwards', () => {
    expect(
      fundingTimesBetween(at('2026-10-26T10:00:00Z'), at('2026-10-26T10:00:00Z'), EIGHT_HOURLY),
    ).toEqual([]);
    expect(
      fundingTimesBetween(at('2026-10-26T12:00:00Z'), at('2026-10-26T06:00:00Z'), EIGHT_HOURLY),
    ).toEqual([]);
  });

  it('counts a week of eight-hourly funding', () => {
    expect(
      fundingCountBetween(at('2026-10-26T00:00:00Z'), at('2026-11-02T00:00:00Z'), EIGHT_HOURLY),
    ).toBe(21);
  });

  it('refuses a schedule that would drift against the UTC day', () => {
    expect(() =>
      nextFundingAfter(at('2026-10-26T00:00:00Z'), { intervalHours: 5, offsetHours: 0 }),
    ).toThrow(/divide 24 hours/);
  });

  it('refuses an offset at or beyond the interval', () => {
    expect(() =>
      nextFundingAfter(at('2026-10-26T00:00:00Z'), { intervalHours: 8, offsetHours: 8 }),
    ).toThrow(/offset/);
  });
});

describe('annualisedFundingPercent', () => {
  it('turns a rate that looks like nothing into one that does not', () => {
    // 0.01% every 8 hours is 1,095 charges a year.
    expect(annualisedFundingPercent(0.0001, 8)).toBeCloseTo(10.95, 2);
  });

  it('scales with how often funding is charged', () => {
    expect(annualisedFundingPercent(0.0001, 1)).toBeCloseTo(87.6, 1);
  });

  it('carries the sign, because a short can be paid to hold', () => {
    expect(annualisedFundingPercent(-0.0001, 8)).toBeCloseTo(-10.95, 2);
  });
});

describe('fundingPayer', () => {
  it('has longs pay when the rate is positive', () => {
    expect(fundingPayer(0.0001)).toBe('LONG');
    expect(fundingPayer(-0.0001)).toBe('SHORT');
    expect(fundingPayer(0)).toBe('NOBODY');
  });
});
