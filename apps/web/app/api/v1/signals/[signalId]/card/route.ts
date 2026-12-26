import { decodeCard } from '@/lib/api/decode/trade';
import { API_SYMBOL } from '@/lib/api/symbols';
import { toPreview } from '@/lib/server/trade-api';
import { callApi, respond } from '@/lib/server/upstream';

/**
 * POST /api/v1/signals/{id}/card
 *
 * The card for a trade a strategy or rule is asking about, built by the api at
 * the live price. This only translates it into the shape every card screen
 * reads, as `cards/preview` does; it computes no figure. POST only: asking
 * saves a card.
 */
const UNREADABLE = 'The service sent something this app could not read. Nothing is shown.';

export async function POST(
  request: Request,
  context: { params: Promise<{ signalId: string }> },
): Promise<Response> {
  const { signalId } = await context.params;
  if (!/^[0-9a-f-]{36}$/i.test(signalId)) {
    return Response.json({ detail: 'We could not find that trade.' }, { status: 404 });
  }
  const result = await callApi(request, 'POST', `/v1/signals/${signalId}/card`, { body: {} });
  if (result.status !== 200) return respond(result);
  const card = decodeCard(result.body);
  const instrument =
    card === null
      ? undefined
      : Object.keys(API_SYMBOL).find((key) => API_SYMBOL[key] === card.symbol);
  if (card === null || instrument === undefined) {
    return Response.json({ detail: UNREADABLE }, { status: 502 });
  }
  return Response.json(toPreview(card, instrument), { headers: { 'cache-control': 'no-store' } });
}
