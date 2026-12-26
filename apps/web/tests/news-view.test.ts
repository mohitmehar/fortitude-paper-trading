import { describe, expect, it } from 'vitest';

import {
  apiSymbolOf,
  byIstDay,
  headlinesNear,
  istClock,
  istDayLabel,
  pctChange,
  rowStates,
} from '../lib/news-view';
import {
  absPct,
  behavesFrom,
  filingsFrom,
  pctOn10kPaise,
  reactionsFrom,
  stamped,
} from '../lib/research';

const stamp = (value: string, unit = '%', source = 'Our prices') => ({
  value,
  unit,
  source,
  source_url: null,
  as_of: '2026-11-17T10:00:00+00:00',
  fetched_at: '2026-11-17T10:00:00+00:00',
  stamp: `${source} · 17 Nov 2026 15:30 IST`,
});

describe('the news route segment', () => {
  it('takes a web id or the api symbol, and nothing else', () => {
    expect(apiSymbolOf('gold')).toBe('XAUTUSD');
    expect(apiSymbolOf('XAUTUSD')).toBe('XAUTUSD');
    expect(apiSymbolOf('xautusd')).toBe('XAUTUSD');
    expect(apiSymbolOf('bitcoin')).toBeNull();
  });
});

describe('IST clocks and the week', () => {
  const now = new Date('2026-11-17T12:12:00Z'); // Tue 5:42 pm IST

  it('says the time in IST', () => {
    expect(istClock(now)).toBe('5:42 pm');
  });

  it('names today and tomorrow by the IST date, not the UTC one', () => {
    expect(istDayLabel('2026-11-17T20:00:00Z', now)).toMatch(/^Tomorrow · /); // 1:30 am IST Wed
    expect(istDayLabel('2026-11-17T03:00:00Z', now)).toMatch(/^Today · /);
  });

  it('marks past, next-for-this-market and other-market events', () => {
    const events = [
      { id: 'a', startsAt: '2026-11-17T08:00:00Z', instruments: ['XAUTUSD'] },
      { id: 'b', startsAt: '2026-11-17T15:00:00Z', instruments: ['OILUSD'] },
      { id: 'c', startsAt: '2026-11-18T13:30:00Z', instruments: ['XAUTUSD', 'SPYBUSD'] },
    ];
    const s = rowStates(events, 'XAUTUSD', now);
    expect(s.get('a')).toEqual({ past: true, next: false, other: false });
    expect(s.get('b')).toEqual({ past: false, next: false, other: true });
    expect(s.get('c')).toEqual({ past: false, next: true, other: false });
    expect(byIstDay(events).map(([day, list]) => [day, list.length])).toEqual([
      ['2026-11-17', 2],
      ['2026-11-18', 1],
    ]);
  });

  it('finds headlines within an hour either side', () => {
    const at = Date.parse('2026-11-17T10:00:00Z');
    const rows = [{ at: at - 59 * 60_000 }, { at: at + 61 * 60_000 }];
    expect(headlinesNear(rows, at)).toEqual([rows[0]]);
  });

  it('labels a chart move in percent, from integer basis points', () => {
    expect(pctChange(100, 100.85)).toBe('+0.85%');
    expect(pctChange(100, 99)).toBe('-1.00%');
    expect(pctChange(0, 1)).toBeNull();
  });
});

describe('research panels', () => {
  it('drops a figure that arrives without its source', () => {
    expect(stamped({ value: '1', unit: '%', stamp: 'x' })).toBeNull();
    expect(stamped(stamp('1.2'))?.source).toBe('Our prices');
  });

  it('reads how it behaves, in percent and integer paise', () => {
    const b = behavesFrom({
      typical_day_move: stamp('1.10'),
      funding_now: stamp('-12', 'paise a day on Rs 10,000'),
      open_interest_now: stamp('4800000000', 'paise at the mark'),
    });
    expect(b.typicalDayPct?.pct).toBe('1.10');
    expect(b.fundingPerDayOn10k?.paise).toBe(-12n);
    expect(b.openInterest?.paise).toBe(4_800_000_000n);
    expect(b.typicalHourPct).toBeNull();
  });

  it('puts a percent on ₹10,000 without a float', () => {
    expect(pctOn10kPaise('1.1')).toBe(1_100_0n); // ₹110
    expect(pctOn10kPaise('0.85')).toBe(8_500n); // ₹85
    expect(pctOn10kPaise('-2')).toBe(-20_000n);
    expect(pctOn10kPaise('nope')).toBeNull();
    expect(absPct('-1.6')).toBe('1.6');
  });

  it('reads past reactions, and says so when there were too few', () => {
    const r = reactionsFrom({
      CPI: {
        after_1h: {
          n: stamp('4', 'events'),
          median: stamp('1.2'),
          low: stamp('0.9'),
          high: stamp('1.9'),
        },
        after_24h: { n: stamp('1', 'events'), note: 'Not enough past events' },
      },
      EIA: { note: 'Not enough past events' },
    });
    expect(r[0]?.after1h).toMatchObject({ events: 4, medianPct: '1.2', highPct: '1.9' });
    expect(r[0]?.after24h?.note).toBe('Not enough past events');
    expect(r[1]?.note).toBe('Not enough past events');
  });

  it('reads filings and the earnings dates', () => {
    const f = filingsFrom({
      next_earnings: {
        title: 'Nvidia earnings',
        when: stamp('19 Nov 2026', 'date', 'Our calendar'),
      },
      last_earnings: { note: 'Last earnings: not entered yet' },
      filings: [{ form: '10-Q', filed: stamp('2026-10-29', 'filed', 'SEC EDGAR') }, { form: 1 }],
    });
    expect(f.next).toMatchObject({ title: 'Nvidia earnings' });
    expect(f.last).toEqual({ note: 'Last earnings: not entered yet' });
    expect(f.filings).toHaveLength(1);
  });
});
