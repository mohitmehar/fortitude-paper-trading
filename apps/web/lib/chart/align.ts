import type { IndicatorKey } from '../contracts';

type Series = Partial<Record<IndicatorKey, (number | null)[]>>;

/**
 * Line indicator values up with the candles on screen by bar time.
 *
 * The chart engine draws a series by position against the candles it holds,
 * so each series is re-laid onto the candle times here: a value goes on the
 * candle whose time matches its own, and a candle with no matching value stays
 * `null`. Without `times` (an older server) the arrays are taken as already
 * aligned. A series whose length disagrees with its times is dropped rather
 * than drawn shifted. Values are moved, never computed (D7).
 */
export function alignToCandles(
  candleTimes: readonly number[],
  series: Series,
  times: readonly number[] | undefined,
): Series {
  if (times === undefined) return series;
  const at = new Map<number, number>();
  times.forEach((t, i) => at.set(t, i));
  const out: Series = {};
  for (const [key, values] of Object.entries(series) as [IndicatorKey, (number | null)[]][]) {
    if (values.length !== times.length) continue;
    out[key] = candleTimes.map((t) => {
      const i = at.get(t);
      return i === undefined ? null : (values[i] ?? null);
    });
  }
  return out;
}
