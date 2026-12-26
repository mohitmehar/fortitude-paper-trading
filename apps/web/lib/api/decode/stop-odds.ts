/**
 * `GET /v1/instruments/{symbol}/stop-odds`, decoded without trust.
 *
 * The real contract (`StopOddsOut` in `services/api/fortitude_api/
 * schemas_trade.py`):
 *
 *   query:  stop_pct="1.50", days=90
 *   200:    { status: "ok", stop_pct, days_requested, days_found,
 *             hit_long: int, hit_short: int, message: null }
 *           { status: "not_enough_history", ... hit_long: null, hit_short: null }
 *
 * `hit_long` is how many days moved at least `stop_pct` against a buy and
 * `hit_short` against a sell, so the side picks the count.
 *
 * Fails closed. Anything else - another status, a count that is not a whole
 * number, hits above the days counted, no days, a count missing for the side
 * asked about - is "unavailable", which the ladder renders as "odds not known
 * yet". A malformed answer can never become a number on the screen.
 */

export type StopOdds =
  | { kind: 'known'; hits: number; windows: number }
  | { kind: 'unknown'; reason: 'not_enough_history' | 'unavailable' };

const UNAVAILABLE: StopOdds = { kind: 'unknown', reason: 'unavailable' };

function wholeNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isSafeInteger(value) ? value : null;
}

export function decodeStopOdds(body: unknown, side: 'buy' | 'sell'): StopOdds {
  if (typeof body !== 'object' || body === null) return UNAVAILABLE;
  const record = body as Record<string, unknown>;
  if (record.status === 'not_enough_history') {
    return { kind: 'unknown', reason: 'not_enough_history' };
  }
  if (record.status !== 'ok') return UNAVAILABLE;
  const windows = wholeNumber(record.days_found);
  const hits = wholeNumber(side === 'buy' ? record.hit_long : record.hit_short);
  if (windows === null || hits === null) return UNAVAILABLE;
  if (hits < 0 || windows <= 0 || hits > windows) return UNAVAILABLE;
  return { kind: 'known', hits, windows };
}
