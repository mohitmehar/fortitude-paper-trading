import { stopInDollars } from '@/lib/server/stop-rupees';
import { callApi, respond } from '@/lib/server/upstream';

/**
 * GET /api/v1/positions/{symbol}/stop-preview?stop_rupees=
 *
 * "If the stop hits: -X", before he confirms a move. The rupee loss is the
 * api's own (`GET /v1/positions/{symbol}/stop-preview?stop=`, which prices the
 * stop without moving it); this only turns his rupee price into the dollar
 * price that route takes. If the api has no such route yet, its 404 comes back
 * and the panel simply shows no figure: nothing is worked out here.
 */
export async function GET(
  request: Request,
  context: { params: Promise<{ symbol: string }> },
): Promise<Response> {
  const { symbol } = await context.params;
  const typed = new URL(request.url).searchParams.get('stop_rupees');
  const converted = await stopInDollars(request, symbol, typed);
  if (!converted.ok) {
    return Response.json(
      { detail: converted.detail },
      { status: converted.status, headers: { 'cache-control': 'no-store' } },
    );
  }
  return respond(
    await callApi(request, 'GET', `/v1/positions/${encodeURIComponent(symbol)}/stop-preview`, {
      query: new URLSearchParams({ stop: converted.usd }),
    }),
  );
}
