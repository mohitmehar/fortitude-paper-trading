import { isResolution } from '@/lib/instruments';
import { candlesResponse, isFailure } from '@/lib/server/trade-api';
import { respond } from '@/lib/server/upstream';

/**
 * GET /api/v1/candles?symbol=gold&resolution=1m
 *
 * The chart's bars, the live price, the market state and where Buy and Sell
 * put the three lines - all from the api (`lib/server/trade-api.ts`). Nothing
 * is invented: no price, a stale feed or a shape that does not decode is an
 * error the chart shows, not a chart.
 */
export async function GET(request: Request): Promise<Response> {
  const query = new URL(request.url).searchParams;
  const requested = query.get('resolution') ?? '1m';
  if (!isResolution(requested)) {
    return Response.json({ detail: 'Unknown timeframe.' }, { status: 404 });
  }
  const result = await candlesResponse(request, query.get('symbol') ?? 'gold', requested);
  if (isFailure(result)) return respond(result.failure);
  return Response.json(result, { headers: { 'cache-control': 'no-store' } });
}
