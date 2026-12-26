import { describe, expect, it } from 'vitest';

import {
  calendarNoteFrom,
  decodeCalendar,
  istLabel,
  nextEventFrom,
  usMarketFrom,
} from '../lib/calendar';

/**
 * T6: the market-context strip's "next scheduled event" comes from the api's
 * hand-curated calendar, and only from it.
 */

const NOW = new Date('2026-11-17T10:00:00Z');

function answer(events: unknown[], extra: Record<string, unknown> = {}): unknown {
  return {
    from: NOW.toISOString(),
    to: '2026-11-24T10:00:00+00:00',
    as_of: NOW.toISOString(),
    events,
    updated_at: '2026-11-16T09:00:00+00:00',
    us_market: {
      open: false,
      reason: 'before_open',
      next_open_at: '2026-11-17T14:30:00+00:00',
      next_close_at: null,
    },
    ...extra,
  };
}

function event(over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    id: 'e1',
    kind: 'CPI',
    title: 'US inflation figures',
    instruments: ['XAUTUSD', 'SPYBUSD'],
    starts_at: '2026-11-19T13:30:00+00:00',
    importance: 'high',
    source_url: 'https://www.bls.gov/schedule/2026/home.htm',
    source_note: 'BLS',
    ...over,
  };
}

describe('next scheduled event', () => {
  it('is the soonest future event for this instrument, in IST', () => {
    const decoded = decodeCalendar(
      answer([
        event({ id: 'later', starts_at: '2026-11-20T13:30:00+00:00', title: 'Later' }),
        event({ id: 'oil', instruments: ['OILUSD'], starts_at: '2026-11-17T15:30:00+00:00' }),
        event({ id: 'soon', title: 'US weekly jobless claims', kind: 'CLAIMS' }),
      ]),
    );
    expect(decoded).not.toBeNull();
    const next = nextEventFrom(decoded!, 'XAUTUSD', NOW);
    expect(next).toEqual({
      name: 'US weekly jobless claims',
      kind: 'CLAIMS',
      at: '19 Nov, 19:00 IST',
      inHours: 51.5,
      startsAt: '2026-11-19T13:30:00.000Z',
    });
  });

  it('skips past events and anything beyond a week', () => {
    const decoded = decodeCalendar(
      answer([
        event({ starts_at: '2026-11-17T09:59:00+00:00' }),
        event({ starts_at: '2026-11-25T10:00:01+00:00' }),
      ]),
    );
    expect(nextEventFrom(decoded!, 'XAUTUSD', NOW)).toBeNull();
  });

  it('counts down in tenths of an hour, so a near event is not zero', () => {
    const decoded = decodeCalendar(answer([event({ starts_at: '2026-11-17T10:20:00Z' })]));
    expect(nextEventFrom(decoded!, 'SPYBUSD', NOW)?.inHours).toBe(0.3);
  });
});

describe('decoding fails closed', () => {
  it.each([
    ['not an object', 'nope'],
    ['a naive time', answer([event({ starts_at: '2026-11-19T13:30:00' })])],
    ['an unknown importance', answer([event({ importance: 'huge' })])],
    ['no US session', answer([], { us_market: null })],
  ])('%s gives no answer at all', (_why, body) => {
    expect(decodeCalendar(body)).toBeNull();
  });
});

describe('US session and staleness', () => {
  it('carries the US session from the api', () => {
    expect(usMarketFrom(decodeCalendar(answer([]))!)).toEqual({
      open: false,
      nextOpenAt: '2026-11-17T14:30:00.000Z',
      nextCloseAt: undefined,
    });
  });

  it('says when the calendar was last updated once it is over 8 days old', () => {
    expect(calendarNoteFrom(decodeCalendar(answer([]))!, NOW)).toBeUndefined();
    const old = decodeCalendar(answer([], { updated_at: '2026-11-05T09:00:00+00:00' }))!;
    expect(calendarNoteFrom(old, NOW)).toBe('Calendar last updated 5 Nov');
  });

  it('labels in IST', () => {
    expect(istLabel(new Date('2026-12-09T19:00:00Z'))).toBe('10 Dec, 00:30 IST');
  });
});
