import { API_SYMBOL } from '@/lib/api/symbols';
import { priceToPaise } from '@/lib/server/prices';
import { isFailure, loadInstruments } from '@/lib/server/trade-api';
import { respond } from '@/lib/server/upstream';

/**
 * GET /api/v1/rupee-price?symbol=gold&price=3884.52
 *
 * A dollar price as rupees a unit, at the api's own rate: `priceToPaise`, the
 * conversion the normal daily move already uses. It exists so a screen can say
 * what a fill averaged in rupees (rule 1) without working the rate out in the
 * browser. Read-only, and it answers with nothing but the figure.
 */
export async function GET(request: Request): Promise<Response> {
  const url = new URL(request.url);
  const symbol = API_SYMBOL[url.searchParams.get('symbol') ?? ''];
  const price = url.searchParams.get('price') ?? '';
  if (symbol === undefined || !/^\d+(\.\d+)?$/.test(price)) {
    return Response.json({ detail: 'That price could not be read.' }, { status: 422 });
  }
  const instruments = await loadInstruments(request);
  if (isFailure(instruments)) return respond(instruments.failure);
  const row = instruments.find((i) => i.symbol === symbol);
  if (row === undefined || row.mark === null || row.markPaise === null) {
    return Response.json(
      { detail: 'There is no rupee price for this right now.' },
      { status: 503 },
    );
  }
  const paise = priceToPaise(price, row.mark, row.markPaise);
  if (paise === null) {
    return Response.json({ detail: 'That price could not be read.' }, { status: 422 });
  }
  return Response.json({ paise }, { headers: { 'cache-control': 'no-store' } });
}
