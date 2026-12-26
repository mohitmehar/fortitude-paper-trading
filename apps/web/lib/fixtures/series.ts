/**
 * Candles and indicator values, as the server will send them. **Server only.**
 *
 * D7: "the indicator library lives in Module 4 ... Modules 7 and 8 import it, so
 * charts and rules compute identically." It is Python
 * (`packages/indicators-py`), because the backtester and the rules evaluator
 * import it. So **the browser must not recompute an indicator**, and neither
 * may this file: a second TypeScript implementation would drift from the first
 * silently, which is the one outcome D7 exists to prevent.
 *
 * `series.json` therefore holds *values*, not formulas. It was generated once by
 * running `fortitude_indicators` over a seeded candle fixture; the command is in
 * `docs/schema-requests/module-4.md`. Everything below parses that file and
 * nothing in it computes an indicator.
 *
 * Candles in the fixture are a seeded walk per (instrument, resolution): a
 * daily bar is **not** the aggregate of that instrument's 1-minute bars. It is a
 * fixture for drawing a chart, not a consistent history. `GET /v1/candles`
 * replaces it.
 */

import type { CandleWire, IndicatorKey, IndicatorsResponse, Resolution } from '../contracts';

import seriesFile from './series.json';

const INDICATOR_KEYS: readonly IndicatorKey[] = [
  'sma20',
  'ema20',
  'rsi14',
  'macd',
  'macd_signal',
  'macd_hist',
  'bb_upper',
  'bb_middle',
  'bb_lower',
  'vwap',
];

interface RawSeries {
  bars: string;
  indicators: Record<string, string>;
}

const SERIES = seriesFile.series as unknown as Record<string, RawSeries | undefined>;
const ATR_FIXTURE = seriesFile.atr14_daily_usd as unknown as Record<string, string | undefined>;

export const INDICATOR_VERSION: string = seriesFile.indicator_version;

function key(symbol: string, resolution: Resolution): string {
  return `${symbol}:${resolution}`;
}

/** "time,open,high,low,close,volume" rows into candles the chart can draw. */
export function candles(symbol: string, resolution: Resolution): CandleWire[] {
  const raw = SERIES[key(symbol, resolution)];
  if (raw === undefined) return [];
  return raw.bars.split('\n').map((row) => {
    const cells = row.split(',');
    return {
      time: Number(cells[0]),
      open: Number(cells[1]),
      high: Number(cells[2]),
      low: Number(cells[3]),
      close: Number(cells[4]),
    };
  });
}

/** The newest close, as the decimal string the fixture stored. */
export function lastClose(symbol: string, resolution: Resolution = '1m'): string {
  const raw = SERIES[key(symbol, resolution)];
  if (raw === undefined) return '0';
  const rows = raw.bars.split('\n');
  return rows[rows.length - 1].split(',')[4];
}

/** Closes of the daily series, for the leverage step's past-behaviour counts. */
export function dailyCloses(symbol: string): number[] {
  return candles(symbol, '1d').map((c) => c.close);
}

export function dailyBars(symbol: string): CandleWire[] {
  return candles(symbol, '1d');
}

/**
 * One day's typical move, ATR(14) on daily candles, in dollars.
 *
 * Read from the fixture, not computed. ATR is **not** in
 * `fortitude_indicators` yet; the generator used Wilder's ATR and the gap is
 * filed in `docs/schema-requests/module-4.md`, because the default stop has to
 * come from the same library a rule would read.
 */
export function atr14Daily(symbol: string): string | undefined {
  const value = ATR_FIXTURE[symbol];
  return value === undefined || value === '' ? undefined : value;
}

function parseNumbers(csv: string): (number | null)[] {
  return csv.split(',').map((cell) => (cell === '' ? null : Number(cell)));
}

/** Only the series asked for; anything missing is named, never silently empty. */
export function indicators(
  symbol: string,
  resolution: Resolution,
  wanted: readonly string[],
): IndicatorsResponse {
  const raw = SERIES[key(symbol, resolution)];
  const series: Partial<Record<IndicatorKey, (number | null)[]>> = {};
  const unavailable: string[] = [];

  for (const name of wanted) {
    const known = INDICATOR_KEYS.find((k) => k === name);
    const csv = known === undefined ? undefined : raw?.indicators[known];
    if (known === undefined || csv === undefined) {
      unavailable.push(name);
      continue;
    }
    series[known] = parseNumbers(csv);
  }

  return {
    symbol,
    resolution,
    indicatorVersion: INDICATOR_VERSION,
    series,
    unavailable,
  };
}

export { INDICATOR_KEYS };
