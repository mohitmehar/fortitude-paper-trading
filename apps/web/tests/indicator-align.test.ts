import { describe, expect, it } from 'vitest';

import { alignToCandles } from '../lib/chart/align';

/**
 * Indicator values arrive from the server with their own bar times. On 1m a bar
 * can close between the candles request and the indicators request, so the two
 * arrays can be offset; a value must land on the candle with its own time, or
 * nowhere. Nothing is computed: values are only moved, never made.
 */
describe('alignToCandles', () => {
  const candles = [60, 120, 180, 240];

  it('places each value on the candle with the same time', () => {
    const out = alignToCandles(candles, { sma20: [1, 2, 3, 4, 5] }, [120, 180, 240, 300, 360]);
    expect(out.sma20).toEqual([null, 1, 2, 3]);
  });

  it('leaves a candle the server has no value for empty, never guessed', () => {
    const out = alignToCandles(candles, { rsi14: [null, 7] }, [60, 180]);
    expect(out.rsi14).toEqual([null, null, 7, null]);
  });

  it('falls back to position when the server sends no times', () => {
    const out = alignToCandles(candles, { vwap: [1, 2, 3, 4] }, undefined);
    expect(out.vwap).toEqual([1, 2, 3, 4]);
  });

  it('draws nothing rather than a shifted line when times do not match the values', () => {
    const out = alignToCandles(candles, { ema20: [1, 2, 3] }, [60, 120]);
    expect(out.ema20).toBeUndefined();
  });
});
