import type { LeverageVariant } from '@/lib/contracts';
import { isFailure, leverageResponse } from '@/lib/server/trade-api';
import { respond } from '@/lib/server/upstream';

/**
 * GET /api/v1/leverage/context?instrument&side&max_loss&stop&variant&margin_mode
 *
 * Which of the five levels are allowed, from five real card builds. See
 * `leverageResponse`. The past-days counts are not here: the ladder asks the
 * stop-odds route for those itself.
 */

function variantOf(value: string | null): LeverageVariant {
  return value === 'A' || value === 'B' || value === 'C' || value === 'D' ? value : 'fallback';
}

export async function GET(request: Request): Promise<Response> {
  const q = new URL(request.url).searchParams;
  const stop = q.get('stop');
  const maxLoss = q.get('max_loss');
  if (stop === null) return Response.json({ detail: 'A stop is required.' }, { status: 400 });
  if (maxLoss === null || !/^[1-9]\d*$/.test(maxLoss)) {
    return Response.json({ detail: 'Set the rupees you accept losing.' }, { status: 400 });
  }
  const result = await leverageResponse(request, {
    instrument: q.get('instrument') ?? 'gold',
    side: q.get('side') === 'sell' ? 'sell' : 'buy',
    stop,
    maxLossPaise: maxLoss,
    // Anything other than an explicit "cross" is isolated. A typo must not
    // quietly widen which levels are offered; isolated is the stricter answer.
    marginMode: q.get('margin_mode') === 'cross' ? 'cross' : 'isolated',
    variant: variantOf(q.get('variant')),
  });
  if (isFailure(result)) return respond(result.failure);
  return Response.json(result, { headers: { 'cache-control': 'no-store' } });
}
