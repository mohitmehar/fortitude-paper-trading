/**
 * The chart's time labels, in Asia/Kolkata.
 *
 * Pure functions with no library import, so they can be tested and so the
 * engine file only wires them in. Storage is UTC and display is IST (rule 11);
 * a chart that draws the browser's own zone, or UTC, shows 11:00 to 19:00 when
 * it is 01:20 in India.
 */

const ZONE = 'Asia/Kolkata';

const CLOCK = new Intl.DateTimeFormat('en-IN', {
  timeZone: ZONE,
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
});
const DAY = new Intl.DateTimeFormat('en-IN', { timeZone: ZONE, day: 'numeric', month: 'short' });
const MONTH = new Intl.DateTimeFormat('en-IN', { timeZone: ZONE, month: 'short' });
const YEAR = new Intl.DateTimeFormat('en-IN', { timeZone: ZONE, year: 'numeric' });
const FULL = new Intl.DateTimeFormat('en-IN', {
  timeZone: ZONE,
  day: 'numeric',
  month: 'short',
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
});

/** Lightweight Charts' `TickMarkType`, by value, so this file needs no import of it. */
const YEAR_TICK = 0;
const MONTH_TICK = 1;
const DAY_TICK = 2;

/** "01:20" for a bar time (seconds since the epoch), on the Kolkata clock. */
export function istClock(seconds: number): string {
  return CLOCK.format(new Date(seconds * 1000)).replace(/^24:/, '00:');
}

/** One label on the time axis: the clock for a time, the date where the day, month or year turns. */
export function istTick(seconds: number, kind: number): string {
  const at = new Date(seconds * 1000);
  if (kind === YEAR_TICK) return YEAR.format(at);
  if (kind === MONTH_TICK) return MONTH.format(at);
  if (kind === DAY_TICK) return DAY.format(at);
  return istClock(seconds);
}

/** The crosshair's time: the date and the Kolkata clock. */
export function istCrosshair(seconds: number): string {
  return `${FULL.format(new Date(seconds * 1000))} IST`;
}
