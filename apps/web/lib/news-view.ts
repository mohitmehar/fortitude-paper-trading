/**
 * Small pure helpers for the news screen (S16 / T6 / T9).
 *
 * Every clock here is IST, the only clock a trader is shown, except the one
 * New York clock the US-market tile names as such. Nothing reads the time
 * itself: each function is given `now`, so a render never calls `Date.now()`.
 */

import { API_SYMBOL } from './api/symbols';

/** api symbol -> the web app's id ("XAUTUSD" -> "gold"). */
export const WEB_ID: Readonly<Record<string, string>> = Object.fromEntries(
  Object.entries(API_SYMBOL).map(([id, symbol]) => [symbol, id]),
);

/** Read a route segment as an api symbol: a web id ("gold") or a symbol itself. */
export function apiSymbolOf(segment: string): string | null {
  const decoded = decodeURIComponent(segment);
  if (API_SYMBOL[decoded.toLowerCase()] !== undefined) return API_SYMBOL[decoded.toLowerCase()]!;
  const upper = decoded.toUpperCase();
  return WEB_ID[upper] !== undefined ? upper : null;
}

const istClockFormat = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata',
  hour: 'numeric',
  minute: '2-digit',
  hour12: true,
});
const nyClockFormat = new Intl.DateTimeFormat('en-US', {
  timeZone: 'America/New_York',
  hour: 'numeric',
  minute: '2-digit',
  hour12: true,
});
const istDayFormat = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata',
  weekday: 'short',
  day: 'numeric',
  month: 'short',
});

function lower(text: string): string {
  return text.replace(/\s?(AM|PM)$/i, (m) => m.toLowerCase()).replace(/ /g, ' ');
}

/** "5:42 pm", IST. */
export function istClock(at: Date | string): string {
  return lower(istClockFormat.format(typeof at === 'string' ? new Date(at) : at));
}

/** "5:42 am", New York. */
export function nyClock(at: Date | string): string {
  return lower(nyClockFormat.format(typeof at === 'string' ? new Date(at) : at));
}

/** "2026-11-17": the IST calendar date, used to group a week by day. */
export function istDayKey(at: Date | string): string {
  const d = typeof at === 'string' ? new Date(at) : at;
  return new Date(d.getTime() + 330 * 60_000).toISOString().slice(0, 10);
}

/** "Today · Tue 17 Nov", "Tomorrow · Wed 18 Nov", or "Thu 19 Nov". */
export function istDayLabel(at: Date | string, now: Date): string {
  const key = istDayKey(at);
  const label = istDayFormat.format(typeof at === 'string' ? new Date(at) : at).replace(',', '');
  if (key === istDayKey(now)) return `Today · ${label}`;
  if (key === istDayKey(new Date(now.getTime() + 86_400_000))) return `Tomorrow · ${label}`;
  return label;
}

export interface CalendarRowState {
  past: boolean;
  /** The soonest event still ahead for the chosen market. */
  next: boolean;
  /** Listed for other markets, not this one. */
  other: boolean;
}

export function rowStates<T extends { id: string; startsAt: string; instruments: string[] }>(
  events: readonly T[],
  symbol: string,
  now: Date,
): Map<string, CalendarRowState> {
  const t = now.getTime();
  const nextId = events.find(
    (e) => e.instruments.includes(symbol) && Date.parse(e.startsAt) > t,
  )?.id;
  return new Map(
    events.map((e) => [
      e.id,
      {
        past: Date.parse(e.startsAt) <= t,
        next: e.id === nextId,
        other: !e.instruments.includes(symbol),
      },
    ]),
  );
}

/** Group sorted events by IST day, keeping order. */
export function byIstDay<T extends { startsAt: string }>(events: readonly T[]): [string, T[]][] {
  const groups = new Map<string, T[]>();
  for (const e of events) {
    const key = istDayKey(e.startsAt);
    const list = groups.get(key) ?? [];
    list.push(e);
    groups.set(key, list);
  }
  return [...groups.entries()];
}

/** Headlines within `windowMin` minutes either side of `at` (ms). */
export function headlinesNear<T extends { at: number }>(
  rows: readonly T[],
  at: number,
  windowMin = 60,
): T[] {
  return rows.filter((r) => Math.abs(r.at - at) <= windowMin * 60_000);
}

/**
 * A percent change between two prices, as a string with two decimals.
 * Prices, not rupees: this labels a chart, nobody acts on it.
 */
export function pctChange(from: number, to: number): string | null {
  if (!Number.isFinite(from) || !Number.isFinite(to) || from <= 0) return null;
  const bps = Math.round(((to - from) / from) * 10_000);
  const sign = bps < 0 ? '-' : '+';
  const m = Math.abs(bps);
  return `${sign}${Math.floor(m / 100)}.${String(m % 100).padStart(2, '0')}%`;
}

/**
 * "17 Nov, 5:16 pm" for an ISO time with an offset; anything else (already
 * worded by the api) is returned as it came.
 */
export function istStamp(text: string): string {
  if (!/^\d{4}-\d{2}-\d{2}T.*(Z|[+-]\d{2}:\d{2})$/.test(text)) return text;
  const at = new Date(text);
  if (Number.isNaN(at.getTime())) return text;
  const day = new Intl.DateTimeFormat('en-IN', {
    timeZone: 'Asia/Kolkata',
    day: 'numeric',
    month: 'short',
  }).format(at);
  return `${day}, ${istClock(at)}`;
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/**
 * The api's source-and-time line ("Our prices · 2026-11-19 01:13 IST") with
 * the machine date turned into words ("Our prices · 19 Nov, 1:13 am IST").
 * The numbers are the api's own, in the zone it names; only the shape changes.
 * Text with no such date is returned as it came.
 */
export function prettyStamp(text: string): string {
  return text.replace(
    /(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::\d{2})?/g,
    (whole, _y: string, mo: string, d: string, h: string, mi: string) => {
      const month = MONTHS[Number(mo) - 1];
      const hour = Number(h);
      if (month === undefined || hour > 23) return whole;
      const clock = `${hour % 12 === 0 ? 12 : hour % 12}:${mi} ${hour < 12 ? 'am' : 'pm'}`;
      return `${Number(d)} ${month}, ${clock}`;
    },
  );
}
