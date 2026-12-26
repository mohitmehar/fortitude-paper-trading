import type { CandleWire, Resolution } from '../contracts';

/** Seconds in one bar of each timeframe the chart offers. */
export const BAR_SECONDS: Record<Resolution, number> = {
  '1m': 60,
  '5m': 5 * 60,
  '15m': 15 * 60,
  '1h': 60 * 60,
  '4h': 4 * 60 * 60,
  '1d': 24 * 60 * 60,
};

/**
 * The newest bar with the live price folded in, or `null` when the price does
 * not belong on this chart.
 *
 * The stored bars are a backfill and lag the live price, so the chart's right
 * edge is drawn from the latest price the api served: the bar the price falls
 * in is widened to reach it, or a new bar is opened at it. Display only - the
 * api's price is placed, not computed (rule 4). A price older than the newest
 * bar, or one that would open a bar behind it, is ignored rather than drawn.
 */
export function foldLivePrice(
  last: CandleWire | undefined,
  price: number,
  atSeconds: number,
  barSeconds: number,
): CandleWire | null {
  if (!Number.isFinite(price) || price <= 0 || !Number.isFinite(atSeconds) || barSeconds <= 0) {
    return null;
  }
  const open = Math.floor(atSeconds / barSeconds) * barSeconds;
  if (last === undefined) {
    return { time: open, open: price, high: price, low: price, close: price };
  }
  if (open < last.time) return null;
  if (open === last.time) {
    return {
      time: last.time,
      open: last.open,
      high: Math.max(last.high, price),
      low: Math.min(last.low, price),
      close: price,
    };
  }
  return { time: open, open: price, high: price, low: price, close: price };
}
