/**
 * S22's "Coming up": the curated calendar (`GET /v1/calendar`, T6) filtered to
 * the kinds of event and the markets his signed mandate watches.
 *
 * Pure. The calendar is curated by hand in the api's `calendar_events` table;
 * nothing here invents an event, and an event outside his mandate is left out
 * rather than shown greyed, because the agent will not write a card for it.
 *
 * Times arrive in UTC and every label here is IST, the only clock a screen
 * shows. The formatting reads UTC fields shifted by +5:30 so the answer does
 * not depend on the machine's own timezone.
 */

import type { CalendarEventWire } from './calendar';
import { marketName } from './api/decode/agent';
import type { MandateCurrent } from './wire/agent';

export interface ComingUpRow {
  /** The calendar event's id; `/agent/events/{id}` opens its latest card. */
  id: string;
  title: string;
  /** "Wed". */
  weekday: string;
  /** "18". */
  day: string;
  /** "7:00 pm". */
  time: string;
  /** "18 Nov". */
  date: string;
  /** The markets it touches that his mandate covers, in words. */
  markets: string[];
  /** True when it falls after his mandate ends, so no card will be written. */
  afterMandateEnds: boolean;
}

const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const IST_MS = 330 * 60_000;

/** The calendar's kind, as the mandate names it. `CLAIMS` has no mandate kind. */
function mandateKind(kind: string): string {
  return kind === 'earnings' ? 'EARNINGS' : kind.toUpperCase();
}

export function istParts(at: Date): Pick<ComingUpRow, 'weekday' | 'day' | 'time' | 'date'> {
  const ist = new Date(at.getTime() + IST_MS);
  const hours = ist.getUTCHours();
  const minutes = String(ist.getUTCMinutes()).padStart(2, '0');
  const h12 = hours % 12 === 0 ? 12 : hours % 12;
  return {
    weekday: WEEKDAYS[ist.getUTCDay()] ?? '',
    day: String(ist.getUTCDate()),
    time: `${h12}:${minutes} ${hours < 12 ? 'am' : 'pm'}`,
    date: `${ist.getUTCDate()} ${MONTHS[ist.getUTCMonth()] ?? ''}`,
  };
}

/**
 * The events still ahead that his mandate covers, soonest first.
 *
 * An event counts when its kind is one he picked and it touches at least one
 * market he picked. `markets` lists only the ones he picked, because those are
 * the only ones the agent's card will talk about.
 */
export function comingUp(
  events: readonly CalendarEventWire[],
  current: Pick<MandateCurrent, 'eventTypes' | 'instruments' | 'expiresAt'>,
  now: Date,
  limit = 6,
): ComingUpRow[] {
  const kinds = new Set(current.eventTypes);
  const picked = new Set(current.instruments);
  const ends = current.expiresAt === null ? null : Date.parse(current.expiresAt);
  return events
    .filter((e) => e.startsAt.getTime() > now.getTime())
    .filter((e) => kinds.has(mandateKind(e.kind)))
    .map((e) => ({ e, mine: e.instruments.filter((s) => picked.has(s)) }))
    .filter(({ mine }) => mine.length > 0)
    .sort((a, b) => a.e.startsAt.getTime() - b.e.startsAt.getTime())
    .slice(0, limit)
    .map(({ e, mine }) => ({
      id: e.id,
      title: e.title,
      ...istParts(e.startsAt),
      markets: mine.map(marketName),
      afterMandateEnds: ends !== null && !Number.isNaN(ends) && e.startsAt.getTime() > ends,
    }));
}

/**
 * Whole days left on a mandate, rounded up, and how many it ran for.
 *
 * "11 days left" is a count of calendar time, not money, so the arithmetic is
 * the screen's. Null when the server sent no end or the end has passed.
 */
export function daysLeft(
  signedAt: string | null,
  expiresAt: string | null,
  now: Date,
): { left: number; total: number } | null {
  if (expiresAt === null) return null;
  const end = Date.parse(expiresAt);
  if (Number.isNaN(end) || end <= now.getTime()) return null;
  const left = Math.ceil((end - now.getTime()) / 86_400_000);
  const start = signedAt === null ? Number.NaN : Date.parse(signedAt);
  const total = Number.isNaN(start) ? left : Math.max(left, Math.round((end - start) / 86_400_000));
  return { left, total };
}
