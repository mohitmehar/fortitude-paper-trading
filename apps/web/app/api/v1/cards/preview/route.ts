import type { PreviewDraft } from '@/lib/contracts';
import { buildCard, isFailure, toPreview } from '@/lib/server/trade-api';
import { respond } from '@/lib/server/upstream';

/**
 * POST /api/v1/cards/preview
 *
 * Every rupee figure on the ticket, the chart and the card comes back from the
 * api's card builder (`POST /v1/cards`), which sizes the trade, runs the risk
 * engine and answers in paise. This handler only translates the draft in and
 * the card out; it computes no figure of its own.
 *
 * A limit is built at the price he set (`entry`); a market order at the live
 * price. What the engine cannot take is refused in one sentence; see
 * `buildCard`.
 */
interface Body extends PreviewDraft {
  resting?: boolean;
  priceAgeMs?: number;
  now?: string;
}

export async function POST(request: Request): Promise<Response> {
  let body: Body;
  try {
    body = (await request.json()) as Body;
  } catch {
    return Response.json({ detail: 'That draft could not be read.' }, { status: 400 });
  }
  const card = await buildCard(request, body);
  if (isFailure(card)) return respond(card.failure);
  return Response.json(toPreview(card, body.instrument), {
    headers: { 'cache-control': 'no-store' },
  });
}
