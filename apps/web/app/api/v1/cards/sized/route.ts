import type { SizedDraft } from '@/lib/contracts';
import { isFailure, sizedResponse } from '@/lib/server/trade-api';
import { respond } from '@/lib/server/upstream';

/**
 * POST /api/v1/cards/sized
 *
 * Option A: his stop from Limits on every trade, and his choice of leverage
 * or capital. The engine places the stop and target, builds and checks the
 * card, and counts how often the last 90 days reached each. This handler
 * computes no figure of its own; see `sizedResponse`.
 */
export async function POST(request: Request): Promise<Response> {
  let body: SizedDraft;
  try {
    body = (await request.json()) as SizedDraft;
  } catch {
    return Response.json({ detail: 'That draft could not be read.' }, { status: 400 });
  }
  const sized = await sizedResponse(request, body);
  if (isFailure(sized)) return respond(sized.failure);
  return Response.json(sized, { headers: { 'cache-control': 'no-store' } });
}
