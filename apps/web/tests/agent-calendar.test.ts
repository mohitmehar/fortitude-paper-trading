import { describe, expect, it } from 'vitest';

import { comingUp, daysLeft, istParts } from '../lib/agent-calendar';
import type { CalendarEventWire } from '../lib/calendar';

/**
 * S22's "Coming up" is the curated calendar filtered to his mandate. It never
 * invents an event and never lists one the agent will not write a card for.
 */

const NOW = new Date('2026-11-17T06:00:00Z');

function ev(id: string, kind: string, startsAt: string, instruments: string[]): CalendarEventWire {
  return {
    id,
    kind,
    title: `${kind} release`,
    instruments,
    startsAt: new Date(startsAt),
    sourceNote: null,
    sourceUrl: null,
    importance: 'high',
  };
}

const EVENTS = [
  ev('cpi', 'CPI', '2026-11-18T13:30:00Z', ['XAUTUSD', 'SLVONUSD', 'QQQX']),
  ev('eia', 'EIA', '2026-11-18T15:30:00Z', ['OILUSD']),
  ev('nvda', 'earnings', '2026-11-18T21:00:00Z', ['NVDAX', 'QQQX']),
  ev('past', 'CPI', '2026-11-16T13:30:00Z', ['XAUTUSD']),
  ev('fomc', 'FOMC', '2026-12-09T19:00:00Z', ['XAUTUSD']),
  ev('claims', 'CLAIMS', '2026-11-19T13:30:00Z', ['XAUTUSD']),
];

const MANDATE = {
  eventTypes: ['CPI', 'FOMC', 'EARNINGS', 'JOBS'],
  instruments: ['XAUTUSD', 'QQQX'],
  expiresAt: '2026-11-26T13:10:00+00:00',
};

describe('coming up, from GET /v1/calendar', () => {
  it('keeps only events of a kind he picked that touch a market he picked, soonest first', () => {
    const rows = comingUp(EVENTS, MANDATE, NOW);
    expect(rows.map((r) => r.id)).toEqual(['cpi', 'nvda', 'fomc']);
  });

  it('names only the markets his mandate covers, in words', () => {
    const [cpi] = comingUp(EVENTS, MANDATE, NOW);
    expect(cpi?.markets).toEqual(['Gold', 'Nasdaq 100']);
  });

  it('shows the time in India: 13:30 UTC is 7:00 pm IST', () => {
    const [cpi] = comingUp(EVENTS, MANDATE, NOW);
    expect(cpi).toMatchObject({ weekday: 'Wed', day: '18', time: '7:00 pm', date: '18 Nov' });
    expect(istParts(new Date('2026-11-18T21:00:00Z')).time).toBe('2:30 am');
    expect(istParts(new Date('2026-11-18T21:00:00Z')).weekday).toBe('Thu');
  });

  it('marks an event after the mandate ends, because no card will be written for it', () => {
    const rows = comingUp(EVENTS, MANDATE, NOW);
    expect(rows.find((r) => r.id === 'fomc')?.afterMandateEnds).toBe(true);
    expect(rows.find((r) => r.id === 'cpi')?.afterMandateEnds).toBe(false);
  });

  it('is empty when nothing matches, rather than padding with other events', () => {
    expect(comingUp(EVENTS, { ...MANDATE, eventTypes: ['OPEC'] }, NOW)).toEqual([]);
  });
});

describe('days left on the mandate', () => {
  it('rounds up, and knows how long it ran for', () => {
    expect(daysLeft('2026-11-12T13:10:00+00:00', '2026-11-26T13:10:00+00:00', NOW)).toEqual({
      left: 10,
      total: 14,
    });
  });

  it('is null once it has ended or when no end was sent', () => {
    expect(daysLeft(null, '2026-11-01T00:00:00Z', NOW)).toBeNull();
    expect(daysLeft(null, null, NOW)).toBeNull();
  });
});
