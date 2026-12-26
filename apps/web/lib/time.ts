/**
 * Time, for the screen.
 *
 * Storage is UTC `timestamptz` everywhere; display is Asia/Kolkata (R11). Those
 * are not interchangeable and this module is the seam between them.
 *
 * The trading day - which daily loss limits and trade counts are measured
 * against - starts at 00:00 UTC, which is 05:30 IST. So "today" on a limits
 * screen is not the same as "today" on the trader's wall clock, and saying which
 * one a figure means is part of showing it.
 */

import { formatIstTime, formatUtcTime, IST_OFFSET_MINUTES, toIstParts } from '@fortitude/core';

export { formatIstTime, formatUtcTime, IST_OFFSET_MINUTES, toIstParts };

const MS_PER_DAY = 86_400_000;

/**
 * The UTC date the trading day belongs to, as "2026-11-05".
 *
 * The boundary is 00:00 UTC, so this is simply the UTC calendar date - stated
 * explicitly because reading it off a local clock is the obvious mistake.
 */
export function tradingDay(at: Date): string {
  return at.toISOString().slice(0, 10);
}

/** When the current trading day ends, which is when daily limits reset. */
export function tradingDayEnd(at: Date): Date {
  const start = Date.parse(`${tradingDay(at)}T00:00:00Z`);
  return new Date(start + MS_PER_DAY);
}

/**
 * "today, resetting 05:30 IST" — the label a daily figure needs.
 *
 * A limit that resets at an hour the trader is asleep is a surprise unless the
 * screen says so.
 */
export function tradingDayLabel(at: Date): string {
  const resetsAt = tradingDayEnd(at);
  return `${tradingDay(at)} (resets ${formatIstTime(resetsAt)} IST)`;
}
