import { describe, expect, it } from 'vitest';

import { decodeStopOdds } from '../lib/api/decode/stop-odds';
import { stopPriceFor } from '../lib/stop-price';

const OK = {
  symbol: 'XAUTUSD',
  status: 'ok',
  stop_pct: '1.5',
  days_requested: 90,
  days_found: 90,
  hit_long: 18,
  hit_short: 11,
  message: null,
};

describe('decodeStopOdds fails closed', () => {
  it('reads a real count, by side', () => {
    expect(decodeStopOdds(OK, 'buy')).toEqual({ kind: 'known', hits: 18, windows: 90 });
    expect(decodeStopOdds(OK, 'sell')).toEqual({ kind: 'known', hits: 11, windows: 90 });
  });
  it('reads not enough history', () => {
    expect(
      decodeStopOdds(
        { ...OK, status: 'not_enough_history', days_found: 44, hit_long: null, hit_short: null },
        'buy',
      ),
    ).toEqual({ kind: 'unknown', reason: 'not_enough_history' });
  });
  it.each([
    null,
    'ok',
    {},
    { status: 'ok' },
    { ...OK, hit_long: null },
    { ...OK, hit_long: 3.5 },
    { ...OK, hit_long: '3' },
    { ...OK, hit_long: 91 },
    { ...OK, hit_long: -1 },
    { ...OK, days_found: 0, hit_long: 0 },
    { ...OK, days_found: '90' },
    { ...OK, status: 'something_new' },
    // The old guessed shape must not decode: it was never the contract.
    { status: 'ok', hits: 28, windows: 90 },
  ])('never turns %j into a number', (body) => {
    expect(decodeStopOdds(body, 'buy')).toEqual({ kind: 'unknown', reason: 'unavailable' });
  });
  it('does not read the other side when only one count is missing', () => {
    expect(decodeStopOdds({ ...OK, hit_short: null }, 'sell')).toEqual({
      kind: 'unknown',
      reason: 'unavailable',
    });
    expect(decodeStopOdds({ ...OK, hit_short: null }, 'buy')).toEqual({
      kind: 'known',
      hits: 18,
      windows: 90,
    });
  });
});
describe('stopPriceFor', () => {
  it('a buy stop sits below, rounded away from the entry to the tick', () => {
    // 0.50% of 2000 = 10 -> 1990
    expect(stopPriceFor('2000', 'buy', 50n, '0.05')).toBe('1990');
    // 0.83% of 2000 = 16.6 -> 1983.4
    expect(stopPriceFor('2000', 'buy', 83n, '0.05')).toBe('1983.4');
    // 0.8333% would be 1983.34 -> down to 1983.3
    expect(stopPriceFor('2000', 'buy', 83n, '0.1')).toBe('1983.4');
    expect(stopPriceFor('2001', 'buy', 83n, '0.5')).toBe('1984');
  });
  it('a sell stop sits above, rounded up', () => {
    expect(stopPriceFor('2000', 'sell', 83n, '0.5')).toBe('2017');
  });
  it('refuses nonsense', () => {
    expect(stopPriceFor('abc', 'buy', 50n, '0.05')).toBeNull();
    expect(stopPriceFor('2000', 'buy', 0n, '0.05')).toBeNull();
    expect(stopPriceFor('2000', 'buy', 10_000n, '0.05')).toBeNull();
  });
});
