/**
 * `calendar_events` (T6), curated by hand each week. **Server only.**
 *
 * Module 4 owns this table (D7); Modules 5 and 9 read it. The kinds are the
 * ones D7 lists. Tone is facts only: a name, a time and who it affects. Nothing
 * here says an event will move a price, and nothing here names a venue.
 *
 * Events are seeded as offsets from "now" so the next-event marker is always
 * something to look at. The real table holds absolute `timestamptz`.
 */

import type { MarketContextResponse } from '../contracts';

export type EventKind = 'FOMC' | 'CPI' | 'jobs' | 'EIA' | 'OPEC' | 'RBI' | 'earnings';

export interface CalendarEvent {
  id: string;
  name: string;
  kind: EventKind;
  /** Hours from now; the real column is `starts_at timestamptz`. */
  inHours: number;
  instruments: readonly string[];
  importance: 'high' | 'medium' | 'low';
  sourceUrl: string;
}

/**
 * Which events reach which instruments (spec 04's default): the three
 * macro releases reach everything, oil gets its own two, a single stock gets
 * its earnings, and gold and silver also follow FOMC and CPI.
 */
const ALL = ['gold', 'silver', 'crude', 'qqqx', 'spyx', 'nvdax', 'tslax', 'aaplx'] as const;

export const CALENDAR: readonly CalendarEvent[] = [
  {
    id: 'ev-1',
    name: 'US jobs report',
    kind: 'jobs',
    inHours: 20,
    instruments: ALL,
    importance: 'high',
    sourceUrl: 'https://www.bls.gov/schedule/news_release/',
  },
  {
    id: 'ev-2',
    name: 'US oil stockpiles',
    kind: 'EIA',
    inHours: 2,
    instruments: ['crude'],
    importance: 'medium',
    sourceUrl: 'https://www.eia.gov/petroleum/supply/weekly/',
  },
  {
    id: 'ev-3',
    name: 'US inflation figures',
    kind: 'CPI',
    inHours: 76,
    instruments: ALL,
    importance: 'high',
    sourceUrl: 'https://www.bls.gov/schedule/news_release/',
  },
  {
    id: 'ev-4',
    name: 'Nvidia results',
    kind: 'earnings',
    inHours: 54,
    instruments: ['nvdax'],
    importance: 'high',
    sourceUrl: 'https://investor.nvidia.com/events-and-presentations/',
  },
  {
    id: 'ev-5',
    name: 'US rate decision',
    kind: 'FOMC',
    inHours: 150,
    instruments: ALL,
    importance: 'high',
    sourceUrl: 'https://www.federalreserve.gov/monetarypolicy/fomccalendar.htm',
  },
  {
    id: 'ev-6',
    name: 'RBI policy statement',
    kind: 'RBI',
    inHours: 120,
    instruments: ['gold', 'silver'],
    importance: 'medium',
    sourceUrl: 'https://www.rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx',
  },
  {
    id: 'ev-7',
    name: 'OPEC+ meeting',
    kind: 'OPEC',
    inHours: 200,
    instruments: ['crude'],
    importance: 'medium',
    sourceUrl: 'https://www.opec.org/opec_web/en/press_room/',
  },
];

/** Days since the curator last imported the weekly CSV (Assumption: 3). */
export const CALENDAR_AGE_DAYS = 3;
/** Over this and the screen says when the calendar was last updated. */
const STALE_AFTER_DAYS = 8;

/** The IST wall clock of an event, which is the only clock a screen shows. */
export function istLabel(at: Date): string {
  const ist = new Date(at.getTime() + 330 * 60_000);
  const day = ist.getUTCDate();
  const month = [
    'Jan',
    'Feb',
    'Mar',
    'Apr',
    'May',
    'Jun',
    'Jul',
    'Aug',
    'Sep',
    'Oct',
    'Nov',
    'Dec',
  ][ist.getUTCMonth()];
  const hours = String(ist.getUTCHours()).padStart(2, '0');
  const minutes = String(ist.getUTCMinutes()).padStart(2, '0');
  return `${day} ${month}, ${hours}:${minutes} IST`;
}

/** The earliest event in the next 7 days that affects this instrument. */
export function nextEvent(instrument: string, now: Date): MarketContextResponse['nextEvent'] {
  const soonest = CALENDAR.filter(
    (e) => e.instruments.includes(instrument) && e.inHours > 0 && e.inHours <= 7 * 24,
  ).sort((a, b) => a.inHours - b.inHours)[0];
  if (soonest === undefined) return null;
  return {
    name: soonest.name,
    kind: soonest.kind,
    at: istLabel(new Date(now.getTime() + soonest.inHours * 3_600_000)),
    inHours: soonest.inHours,
  };
}

/** Hours to the next event, for the "trading into an event" nudge. */
export function hoursToNextEvent(instrument: string): number | null {
  const soonest = CALENDAR.filter((e) => e.instruments.includes(instrument) && e.inHours > 0).sort(
    (a, b) => a.inHours - b.inHours,
  )[0];
  return soonest === undefined ? null : soonest.inHours;
}

export function calendarNote(now: Date, ageDays = CALENDAR_AGE_DAYS): string | undefined {
  if (ageDays <= STALE_AFTER_DAYS) return undefined;
  const updated = new Date(now.getTime() - ageDays * 86_400_000);
  return `Calendar last updated ${istLabel(updated).split(',')[0]}`;
}
