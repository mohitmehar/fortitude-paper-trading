/**
 * The chart's indicator series, answered by the api. **Server only.**
 *
 * The api computes them with `fortitude_indicators` (D7) over the very bars
 * `/v1/instruments/{symbol}/candles` returns for the same interval and range,
 * which is why this asks with `RANGE_FOR` - the one table the candles route
 * uses. This file translates names and shapes and nothing else: it computes no
 * indicator and fills no gap. A value the api sent as `null` stays `null`.
 *
 * Fails closed: an answer that does not decode is a 502, never a series.
 */

import type { IndicatorsResponse, Resolution } from '../contracts';
import { API_SYMBOL } from '../api/symbols';
import { callApi } from './upstream';
import { RANGE_FOR, isFailure, type Failure } from './trade-api';

export { isFailure };

const DECIMAL = /^-?\d+(\.\d+)?$/;
const UNREADABLE = 'The service sent something this app could not read. Nothing is shown.';

function fail(status: number, detail: string): Failure {
  return { failure: { status, body: { detail }, setCookies: [] } };
}

type Rec = Record<string, unknown>;

function rec(value: unknown): Rec | null {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Rec)
    : null;
}

/** The api's body into the chart's shape, or `null` if any part of it is off. */
export function decodeIndicators(
  body: unknown,
  instrumentId: string,
  resolution: Resolution,
): IndicatorsResponse | null {
  const r = rec(body);
  if (r === null) return null;
  if (typeof r.indicator_version !== 'string') return null;
  if (!Array.isArray(r.times) || !Array.isArray(r.unavailable)) return null;
  const rawSeries = rec(r.series);
  if (rawSeries === null) return null;

  const times: number[] = [];
  for (const t of r.times) {
    const when = typeof t === 'string' ? Date.parse(t) : Number.NaN;
    if (Number.isNaN(when)) return null;
    times.push(Math.floor(when / 1000));
  }

  const series: Record<string, (number | null)[]> = {};
  for (const [name, values] of Object.entries(rawSeries)) {
    if (!Array.isArray(values) || values.length !== times.length) return null;
    const out: (number | null)[] = [];
    for (const v of values) {
      if (v === null) out.push(null);
      else if (typeof v === 'string' && DECIMAL.test(v)) out.push(Number(v));
      else return null;
    }
    series[name] = out;
  }

  const unavailable: string[] = [];
  for (const name of r.unavailable) {
    if (typeof name !== 'string') return null;
    unavailable.push(name);
  }

  return {
    symbol: instrumentId,
    resolution,
    indicatorVersion: r.indicator_version,
    series: series as IndicatorsResponse['series'],
    unavailable,
    times,
  };
}

export async function indicatorsResponse(
  request: Request,
  instrumentId: string,
  resolution: Resolution,
  names: string | null,
): Promise<IndicatorsResponse | Failure> {
  const symbol = API_SYMBOL[instrumentId];
  if (symbol === undefined) return fail(404, 'Unknown instrument.');
  const query = new URLSearchParams({ interval: resolution, range: RANGE_FOR[resolution] });
  if (names !== null && names.trim() !== '') query.set('names', names);
  const result = await callApi(request, 'GET', `/v1/instruments/${symbol}/indicators`, { query });
  if (result.status !== 200) return { failure: result };
  return decodeIndicators(result.body, instrumentId, resolution) ?? fail(502, UNREADABLE);
}
