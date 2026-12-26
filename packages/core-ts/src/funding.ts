/**
 * The funding clock.
 *
 * A perpetual future has no expiry, so nothing forces its price back to spot.
 * Funding is the mechanism that does: at a fixed interval, whichever side is
 * "crowded" pays the other. A positive rate means longs pay shorts.
 *
 * Why this module exists at all: **funding is usually the largest cost of
 * holding a perp**, far larger than trading fees. A backtest that charges fees
 * but not funding will overstate the returns of any strategy that holds for
 * more than a few hours, and will do so silently.
 *
 * The schedule is per contract because venues differ — eight-hourly is the
 * common case, but one- and four-hour intervals exist.
 */

import type { PerpContract } from './types';

const MS_PER_HOUR = 3_600_000;

export interface FundingSchedule {
  /** Hours between settlements. */
  intervalHours: number;
  /** Hours after UTC midnight at which the first settlement of the day falls. */
  offsetHours: number;
}

export function scheduleOf(contract: PerpContract): FundingSchedule {
  return {
    intervalHours: contract.fundingIntervalHours,
    offsetHours: contract.fundingOffsetHours,
  };
}

function assertSchedule(schedule: FundingSchedule): void {
  const { intervalHours, offsetHours } = schedule;
  if (!(intervalHours > 0)) {
    throw new Error(`Funding interval must be positive, got ${intervalHours}`);
  }
  if (24 % intervalHours !== 0) {
    throw new Error(
      `Funding interval must divide 24 hours evenly, got ${intervalHours}. ` +
        'Otherwise the schedule drifts against the UTC day.',
    );
  }
  if (offsetHours < 0 || offsetHours >= intervalHours) {
    throw new Error(
      `Funding offset must be at least 0 and less than the interval, got ${offsetHours}`,
    );
  }
}

/**
 * The first funding settlement strictly after `at`.
 *
 * Strictly after, not at or after: standing exactly on a settlement boundary
 * means that one has just happened, and the question a caller is asking is
 * always "when is the next charge?".
 */
export function nextFundingAfter(at: Date, schedule: FundingSchedule): Date {
  assertSchedule(schedule);
  const step = schedule.intervalHours * MS_PER_HOUR;
  const offset = schedule.offsetHours * MS_PER_HOUR;

  const since = at.getTime() - offset;
  const elapsed = Math.floor(since / step);
  return new Date((elapsed + 1) * step + offset);
}

/** The most recent settlement at or before `at`. */
export function lastFundingAtOrBefore(at: Date, schedule: FundingSchedule): Date {
  assertSchedule(schedule);
  const step = schedule.intervalHours * MS_PER_HOUR;
  const offset = schedule.offsetHours * MS_PER_HOUR;

  const since = at.getTime() - offset;
  return new Date(Math.floor(since / step) * step + offset);
}

/**
 * Every settlement in `(from, to]` — the ones a position held across that
 * window would actually have been charged.
 *
 * The half-open convention matters for backtests. A position opened exactly on
 * a settlement has missed it, and one closed exactly on a settlement has paid
 * it. Getting this backwards shifts every funding cost by one interval.
 */
export function fundingTimesBetween(
  from: Date,
  to: Date,
  schedule: FundingSchedule,
  options: { maxSettlements?: number } = {},
): Date[] {
  assertSchedule(schedule);
  if (to.getTime() <= from.getTime()) return [];

  const limit = options.maxSettlements ?? 100_000;
  const times: Date[] = [];

  let cursor = nextFundingAfter(from, schedule);
  while (cursor.getTime() <= to.getTime()) {
    times.push(cursor);
    if (times.length > limit) {
      throw new Error(
        `More than ${limit} funding settlements between ${from.toISOString()} and ` +
          `${to.toISOString()}. Check the window and the interval.`,
      );
    }
    cursor = new Date(cursor.getTime() + schedule.intervalHours * MS_PER_HOUR);
  }

  return times;
}

/** How many settlements a position held across this window would pay. */
export function fundingCountBetween(from: Date, to: Date, schedule: FundingSchedule): number {
  return fundingTimesBetween(from, to, schedule).length;
}

/**
 * A funding rate expressed as an annual percentage, for display.
 *
 * Venues quote the rate *per interval*, which is a small number that reads as
 * harmless — 0.01% looks like nothing until you notice it is charged three
 * times a day, which is about 11% a year. Showing the annualised figure is the
 * difference between a trader understanding the cost and not.
 *
 * Simple annualisation, not compounded: the rate changes every interval, so
 * compounding a snapshot would imply a precision that is not there.
 */
export function annualisedFundingPercent(ratePerInterval: number, intervalHours: number): number {
  if (!(intervalHours > 0)) throw new Error('intervalHours must be positive');
  const intervalsPerYear = (365 * 24) / intervalHours;
  return ratePerInterval * intervalsPerYear * 100;
}

/** Which side pays at this rate. Positive rate: longs pay shorts. */
export function fundingPayer(ratePerInterval: number): 'LONG' | 'SHORT' | 'NOBODY' {
  if (ratePerInterval > 0) return 'LONG';
  if (ratePerInterval < 0) return 'SHORT';
  return 'NOBODY';
}
