import { isFailure, livePriceResponse } from '@/lib/server/trade-api';
import { respond } from '@/lib/server/upstream';

/**
 * GET /api/v1/live-price?symbol=gold
 *
 * The latest price the api holds for one instrument and how old it is. The
 * chart polls this to draw its right edge and to keep its stale-price state
 * honest; it is one upstream read, not the five the candles route makes.
 */
export async function GET(request: Request): Promise<Response> {
  const result = await livePriceResponse(
    request,
    new URL(request.url).searchParams.get('symbol') ?? 'gold',
  );
  if (isFailure(result)) return respond(result.failure);
  return Response.json(result, { headers: { 'cache-control': 'no-store' } });
}
