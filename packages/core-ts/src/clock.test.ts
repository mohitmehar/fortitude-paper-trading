import { describe, expect, it } from 'vitest';
import {
  formatIstTime,
  formatUtcTime,
  hoursBetween,
  isMarketOpen,
  startOfBar,
  startOfUtcDay,
  timeframeMinutes,
  toIstParts,
} from './clock';

const at = (iso: string) => new Date(iso);

describe('IST display', () => {
  it('reports the IST calendar date, not the UTC one', () => {
    // 19:00 UTC is already past midnight in India.
    const parts = toIstParts(at('2026-10-26T19:00:00Z'));
    expect(parts.date).toBe('2026-10-27');
    expect(parts.minutesOfDay).toBe(30);
  });

  it('renders a zero-padded IST clock', () => {
    expect(formatIstTime(at('2026-10-26T03:45:00Z'))).toBe('09:15');
  });

  it('renders UTC separately, since funding is quoted in it', () => {
    expect(formatUtcTime(at('2026-10-26T08:00:00Z'))).toBe('08:00 UTC');
  });
});

describe('isMarketOpen', () => {
  it('is always true, because perps never close', () => {
    // No weekend, no holiday, no 15:30 bell.
    expect(isMarketOpen()).toBe(true);
  });
});

describe('startOfUtcDay', () => {
  it('anchors the day to UTC midnight', () => {
    expect(startOfUtcDay(at('2026-10-26T19:43:11Z')).toISOString()).toBe(
      '2026-10-26T00:00:00.000Z',
    );
  });
});

describe('startOfBar', () => {
  it('anchors bars to the UTC epoch, as venues do', () => {
    expect(startOfBar(at('2026-10-26T09:37:00Z'), 60).toISOString()).toBe(
      '2026-10-26T09:00:00.000Z',
    );
    expect(startOfBar(at('2026-10-26T09:37:00Z'), 240).toISOString()).toBe(
      '2026-10-26T08:00:00.000Z',
    );
    expect(startOfBar(at('2026-10-26T09:37:00Z'), 1440).toISOString()).toBe(
      '2026-10-26T00:00:00.000Z',
    );
  });

  it('rejects a non-positive timeframe', () => {
    expect(() => startOfBar(at('2026-10-26T09:00:00Z'), 0)).toThrow(/positive/);
  });
});

describe('timeframeMinutes', () => {
  it('covers the crypto timeframes the spec allows', () => {
    expect(timeframeMinutes('1m')).toBe(1);
    expect(timeframeMinutes('4h')).toBe(240);
    expect(timeframeMinutes('12h')).toBe(720);
    expect(timeframeMinutes('1d')).toBe(1440);
  });
});

describe('hoursBetween', () => {
  it('measures a fractional span, for funding accrual', () => {
    expect(hoursBetween(at('2026-10-26T00:00:00Z'), at('2026-10-26T12:30:00Z'))).toBeCloseTo(12.5);
  });
});
