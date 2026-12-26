/**
 * Time.
 *
 * Perpetual futures trade continuously — there is no open, no close and no
 * exchange holiday, so the session logic an equity platform needs has nothing
 * to compute here. What replaces it is the **funding clock**, in `funding.ts`.
 *
 * Two timezones matter and they are not interchangeable:
 *
 * - **UTC** is the venues' clock. Funding settles on UTC boundaries and every
 *   candle is stamped in UTC. All arithmetic happens here.
 * - **IST** is the trader's clock. It is a display concern only.
 *
 * India has no daylight saving, so IST is a fixed UTC+05:30 offset and can be
 * handled by shifting the clock rather than carrying a timezone database.
 */

export const IST_OFFSET_MINUTES = 330;

const MS_PER_HOUR = 3_600_000;
const MS_PER_DAY = 86_400_000;

export interface IstParts {
  /** ISO calendar date in IST, e.g. "2026-10-26". */
  date: string;
  /** Minutes elapsed since IST midnight. */
  minutesOfDay: number;
}

export function toIstParts(at: Date): IstParts {
  const shifted = new Date(at.getTime() + IST_OFFSET_MINUTES * 60_000);
  const year = shifted.getUTCFullYear();
  const month = String(shifted.getUTCMonth() + 1).padStart(2, '0');
  const day = String(shifted.getUTCDate()).padStart(2, '0');

  return {
    date: `${year}-${month}-${day}`,
    minutesOfDay: shifted.getUTCHours() * 60 + shifted.getUTCMinutes(),
  };
}

/** "14:05" — IST wall clock, for headers and timestamps. */
export function formatIstTime(at: Date): string {
  const { minutesOfDay } = toIstParts(at);
  const hours = String(Math.floor(minutesOfDay / 60)).padStart(2, '0');
  const minutes = String(minutesOfDay % 60).padStart(2, '0');
  return `${hours}:${minutes}`;
}

/** "08:35 UTC" — the venues' clock, which is what funding times are quoted in. */
export function formatUtcTime(at: Date): string {
  const hours = String(at.getUTCHours()).padStart(2, '0');
  const minutes = String(at.getUTCMinutes()).padStart(2, '0');
  return `${hours}:${minutes} UTC`;
}

/**
 * Perps never close.
 *
 * This exists so UI code has something honest to call where an equity platform
 * would ask whether the market is open. Venue maintenance windows are a real
 * exception, but they are announced per venue and belong in the adapter, not
 * in a calendar.
 */
export function isMarketOpen(): boolean {
  return true;
}

/** Start of the UTC day containing `at`. VWAP and daily candles anchor here. */
export function startOfUtcDay(at: Date): Date {
  return new Date(Math.floor(at.getTime() / MS_PER_DAY) * MS_PER_DAY);
}

/**
 * Round `at` down to the start of its bar for a given timeframe.
 *
 * Bars are anchored to the UTC epoch, which is what every venue does, so a
 * 4-hour bar begins at 00:00, 04:00, 08:00 UTC and so on.
 */
export function startOfBar(at: Date, timeframeMinutes: number): Date {
  if (timeframeMinutes <= 0) throw new Error('timeframeMinutes must be positive');
  const size = timeframeMinutes * 60_000;
  return new Date(Math.floor(at.getTime() / size) * size);
}

/** Minutes in each timeframe the strategy spec allows. */
export const TIMEFRAME_MINUTES = {
  '1m': 1,
  '5m': 5,
  '15m': 15,
  '30m': 30,
  '1h': 60,
  '4h': 240,
  '12h': 720,
  '1d': 1440,
} as const;

export type Timeframe = keyof typeof TIMEFRAME_MINUTES;

export function timeframeMinutes(timeframe: Timeframe): number {
  return TIMEFRAME_MINUTES[timeframe];
}

/** Hours between two instants, as a fraction. Used for funding accrual. */
export function hoursBetween(from: Date, to: Date): number {
  return (to.getTime() - from.getTime()) / MS_PER_HOUR;
}
