import { stopInDollars } from '@/lib/server/stop-rupees';
import { callApi, respond } from '@/lib/server/upstream';

/**
 * POST /api/v1/positions/{symbol}/stop
 *
 * Move a stop. The trader's stop arrives as a rupee price a unit
 * (`stop_rupees`, the price the ticket takes); this turns it into the dollar
 * price the api takes, at the api's own rate, and passes the api's answer back
 * untouched, including its refusal sentence. The api still checks the move
 * (rule 5); nothing here decides whether it is allowed.
 */
export async function POST(
  request: Request,
  context: { params: Promise<{ symbol: string }> },
): Promise<Response> {
  const { symbol } = await context.params;
  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return Response.json({ detail: 'That could not be read.' }, { status: 400 });
  }
  const typed = (body as { stop_rupees?: unknown } | null)?.stop_rupees;
  const converted = await stopInDollars(request, symbol, typed);
  if (!converted.ok) {
    return Response.json(
      { detail: converted.detail },
      { status: converted.status, headers: { 'cache-control': 'no-store' } },
    );
  }
  return respond(
    await callApi(request, 'POST', `/v1/positions/${encodeURIComponent(symbol)}/stop`, {
      body: { stop: converted.usd },
    }),
  );
}
