/**
 * Where the api is, and whether this process may answer from stand-ins.
 *
 * Two settings, and no third behaviour. **There is no silent fallback**:
 *
 * - `FORTITUDE_API_ORIGIN` names the real api. In development it defaults to
 *   `http://127.0.0.1:8000`, which is where `uv run python -m fortitude_api`
 *   listens. In production it must be set; unset, nothing is reachable and
 *   every call says so.
 * - `FORTITUDE_FIXTURES=1` is the only way to get invented numbers. It serves
 *   the screens that have no api behind them from `lib/server/wire/` and
 *   `lib/fixtures/`. It is never a default and never a fallback for a failed
 *   call: an api that is down is reported as down.
 *
 * Money has no fixture at all. The card, the leverage levels, the candles and
 * the odds come from the engine or they do not come.
 */

export function apiOrigin(): string | null {
  const set = process.env.FORTITUDE_API_ORIGIN?.replace(/\/+$/, '');
  if (set) return set;
  return process.env.NODE_ENV === 'production' ? null : 'http://127.0.0.1:8000';
}

/** True only when somebody asked for stand-ins by name. */
export function fixturesOn(): boolean {
  return process.env.FORTITUDE_FIXTURES === '1';
}
