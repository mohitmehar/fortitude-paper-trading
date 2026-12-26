import { fixturesOn } from '@/lib/server/origin';
import { indicators, INDICATOR_KEYS } from '@/lib/fixtures/series';
import { findInstrument, isResolution } from '@/lib/instruments';
import { indicatorsResponse, isFailure } from '@/lib/server/indicators-api';
import { respond } from '@/lib/server/upstream';

/**
 * `GET /api/v1/indicators?symbol=gold&resolution=1m&names=sma20,rsi14`
 *
 * **Why this endpoint exists at all.** D7 says charts and rules must compute
 * identically, and the library that computes them is Python
 * (`packages/indicators-py`), because the backtester and the rules evaluator
 * import it. A second implementation in TypeScript would be a second answer,
 * and nobody would notice the day they parted company. So the browser asks for
 * values and never works one out.
 *
 * Against the real api this forwards to `/v1/instruments/{symbol}/indicators`
 * (`lib/server/indicators-api.ts`), which computes them over the same bars the
 * candles route returns. Under `FORTITUDE_FIXTURES=1` it answers from the
 * fixture, as before; never as a fallback for a failed call.
 *
 * Omit `names` for every series. A name that cannot be served comes back in
 * `unavailable`, so the chart can say so instead of drawing a flat line.
 */

export async function GET(request: Request): Promise<Response> {
  const url = new URL(request.url);
  const symbol = url.searchParams.get('symbol') ?? 'gold';
  const requested = url.searchParams.get('resolution') ?? '1m';
  if (findInstrument(symbol) === undefined || !isResolution(requested)) {
    return Response.json({ error: 'Unknown instrument or timeframe.' }, { status: 404 });
  }
  const names = url.searchParams.get('names');

  if (!fixturesOn()) {
    const result = await indicatorsResponse(request, symbol, requested, names);
    if (isFailure(result)) return respond(result.failure);
    return Response.json(result, { headers: { 'cache-control': 'no-store' } });
  }

  const wanted =
    names === null || names.trim() === ''
      ? INDICATOR_KEYS
      : names
          .split(',')
          .map((n) => n.trim())
          .filter((n) => n !== '');

  return Response.json(indicators(symbol, requested, wanted));
}
