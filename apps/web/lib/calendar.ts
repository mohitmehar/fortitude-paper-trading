/**
 * The api's curated calendar (`GET /v1/calendar`, T6), read for the screens.
 *
 * Pure: decode the answer, pick the soonest event, word the IST time. The
 * calendar is curated by hand each week in the api's `calendar_events` table;
 * nothing here invents an event, and an answer that does not decode gives
 * no event rather than a guessed one.
 *
 * Times arrive in UTC; every label here is IST, the only clock a screen shows.
 */

import type { MarketContextResponse } from './contracts';

export interface CalendarEventWire {
  id: string;
  kind: string;
  title: string;
  instruments: string[];
  startsAt: Date;
  importance: 'high' | 'medium' | 'low';
  /** Where the curator read it: "BLS release calendar". Shown beside the event. */
  sourceNote: string | null;
  /** https only; anything else is dropped rather than linked. */
  sourceUrl: string | null;
}

export interface UsMarketWire {
  open: boolean;
  nextOpenAt: Date | null;
  nextCloseAt: Date | null;
}

export interface CalendarAnswer {
  events: CalendarEventWire[];
  updatedAt: Date | null;
  usMarket: UsMarketWire;
}

/** Over this many days since the curator last wrote, the screen says so. */
export const STALE_AFTER_DAYS = 8;
/** How far ahead "next scheduled event" looks. */
export const LOOKAHEAD_DAYS = 7;

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** "10 Dec, 19:00 IST". */
export function istLabel(at: Date): string {
  const ist = new Date(at.getTime() + 330 * 60_000);
  const hours = String(ist.getUTCHours()).padStart(2, '0');
  const minutes = String(ist.getUTCMinutes()).padStart(2, '0');
  return `${ist.getUTCDate()} ${MONTHS[ist.getUTCMonth()]}, ${hours}:${minutes} IST`;
}

function record(value: unknown): Record<string, unknown> | null {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function instant(value: unknown): Date | null {
  if (typeof value !== 'string') return null;
  // An offset is required: a time without one is a guess about which clock.
  if (!/(Z|[+-]\d{2}:\d{2})$/.test(value)) return null;
  const at = new Date(value);
  return Number.isNaN(at.getTime()) ? null : at;
}

function decodeEvent(value: unknown): CalendarEventWire | null {
  const r = record(value);
  if (r === null) return null;
  const startsAt = instant(r.starts_at);
  const importance = r.importance;
  if (
    typeof r.id !== 'string' ||
    typeof r.kind !== 'string' ||
    typeof r.title !== 'string' ||
    !Array.isArray(r.instruments) ||
    !r.instruments.every((s) => typeof s === 'string') ||
    startsAt === null ||
    (importance !== 'high' && importance !== 'medium' && importance !== 'low')
  ) {
    return null;
  }
  return {
    id: r.id,
    kind: r.kind,
    title: r.title,
    instruments: r.instruments as string[],
    startsAt,
    importance,
    sourceNote:
      typeof r.source_note === 'string' && r.source_note.trim() !== '' ? r.source_note : null,
    sourceUrl:
      typeof r.source_url === 'string' && r.source_url.startsWith('https://') ? r.source_url : null,
  };
}

/** The whole answer, or null if any part of it is not what the api sends. */
export function decodeCalendar(body: unknown): CalendarAnswer | null {
  const r = record(body);
  if (r === null || !Array.isArray(r.events)) return null;
  const events: CalendarEventWire[] = [];
  for (const raw of r.events) {
    const event = decodeEvent(raw);
    if (event === null) return null;
    events.push(event);
  }
  const updatedAt = r.updated_at === null ? null : instant(r.updated_at);
  if (r.updated_at !== null && updatedAt === null) return null;
  const us = record(r.us_market);
  if (us === null || typeof us.open !== 'boolean') return null;
  const nextOpenAt = us.next_open_at === null ? null : instant(us.next_open_at);
  const nextCloseAt = us.next_close_at === null ? null : instant(us.next_close_at);
  return { events, updatedAt, usMarket: { open: us.open, nextOpenAt, nextCloseAt } };
}

/** The soonest event still ahead, within the lookahead, for one api symbol. */
export function nextEventFrom(
  answer: CalendarAnswer,
  symbol: string,
  now: Date,
): MarketContextResponse['nextEvent'] {
  const horizon = now.getTime() + LOOKAHEAD_DAYS * 86_400_000;
  const soonest = answer.events
    .filter(
      (e) =>
        e.instruments.includes(symbol) &&
        e.startsAt.getTime() > now.getTime() &&
        e.startsAt.getTime() <= horizon,
    )
    .sort((a, b) => a.startsAt.getTime() - b.startsAt.getTime())[0];
  if (soonest === undefined) return null;
  return {
    name: soonest.title,
    kind: soonest.kind,
    at: istLabel(soonest.startsAt),
    // Tenths of an hour, so an event 20 minutes away is 0.3 and not 0.
    inHours: Math.floor((soonest.startsAt.getTime() - now.getTime()) / 360_000) / 10,
    startsAt: soonest.startsAt.toISOString(),
  };
}

/** "Calendar last updated 2 Nov" once the curator is more than 8 days behind. */
export function calendarNoteFrom(answer: CalendarAnswer, now: Date): string | undefined {
  if (answer.updatedAt === null) return undefined;
  const ageDays = (now.getTime() - answer.updatedAt.getTime()) / 86_400_000;
  if (ageDays <= STALE_AFTER_DAYS) return undefined;
  return `Calendar last updated ${istLabel(answer.updatedAt).split(',')[0]}`;
}

/** The US session as the market-context answer carries it. */
export function usMarketFrom(
  answer: CalendarAnswer,
): NonNullable<MarketContextResponse['usMarket']> {
  const { open, nextOpenAt, nextCloseAt } = answer.usMarket;
  return {
    open,
    nextOpenAt: nextOpenAt === null ? undefined : nextOpenAt.toISOString(),
    nextCloseAt: nextCloseAt === null ? undefined : nextCloseAt.toISOString(),
  };
}
