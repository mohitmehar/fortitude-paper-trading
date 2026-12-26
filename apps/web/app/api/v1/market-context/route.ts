import { isFailure, marketContextResponse } from '@/lib/server/trade-api';
import { respond } from '@/lib/server/upstream';

/**
 * GET /api/v1/market-context?instrument=gold
 *
 * Today's move and whether the market is open, from the api's candles and
 * instrument list; the next scheduled event and the US session from the api's
 * hand-curated calendar (`GET /v1/calendar`, T6). Never from a fixture.
 */
export async function GET(request: Request): Promise<Response> {
  const result = await marketContextResponse(
    request,
    new URL(request.url).searchParams.get('instrument') ?? 'gold',
  );
  if (isFailure(result)) return respond(result.failure);
  return Response.json(result, { headers: { 'cache-control': 'no-store' } });
}
