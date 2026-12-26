import { fixturesOn } from '@/lib/server/origin';
import { callApi, respond } from '@/lib/server/upstream';
import { defaultContext, nudgesFor, type NudgeContext } from '@/lib/fixtures/nudges';
import { decodeNudges } from '@/lib/api/decode/nudges';
import { sideToApi } from '@/lib/api/decode/trade';
import { API_SYMBOL } from '@/lib/api/symbols';
import type { NudgesResponse, Side } from '@/lib/contracts';

/**
 * `POST /api/v1/nudges` - the nudges for a draft card or a dragged stop (T12).
 *
 * **Default: the api's `POST /v1/nudges`.** Code there reads his own trades,
 * decides which habits the draft matches, and supplies every reason and every
 * rupee of a cost line; this handler only translates the draft in and checks
 * the answer's shape on the way out. It computes nothing.
 *
 * **Only with `FORTITUDE_FIXTURES=1`: the stand-in** over `lib/fixtures/`,
 * from invented history, so the screens can be walked through.
 *
 * A POST because the draft travels in the body: the card may not be built yet.
 * No nudge blocks anything, so an answer that cannot be read is a 502 and the
 * screens draw no nudge in its place.
 */

interface Body {
  instrument?: string;
  side?: Side;
  maxLossPaise?: string;
  source?: NudgeContext['source'];
  /**
   * Anything a screen knows that the server cannot see yet. The api reads
   * three keys: `cardId`, `newStop` (a dragged stop's price, which code
   * compares with the live stop) and `wideningOpenStop` (the screen's own
   * reading, used only when it sends no price).
   */
  context?: Partial<NudgeContext> & { cardId?: string; newStop?: string };
}

export async function POST(request: Request): Promise<Response> {
  let body: Body;
  try {
    body = (await request.json()) as Body;
  } catch {
    return Response.json({ detail: 'That draft could not be read.' }, { status: 400 });
  }
  return fixturesOn() ? standIn(body) : fromApi(request, body);
}

async function fromApi(request: Request, body: Body): Promise<Response> {
  const symbol = API_SYMBOL[body.instrument ?? ''];
  if (symbol === undefined) {
    return Response.json({ detail: 'Unknown instrument.' }, { status: 404 });
  }
  if (!/^[1-9]\d*$/.test(body.maxLossPaise ?? '')) {
    return Response.json({ detail: 'Set the rupees you accept losing.' }, { status: 422 });
  }
  const context = body.context ?? {};
  const draft: Record<string, unknown> = {
    symbol,
    side: sideToApi(body.side === 'sell' ? 'sell' : 'buy'),
    risk_paise: Number(body.maxLossPaise),
    source: body.source === 'chart' ? 'chart' : 'manual',
    widening_stop: context.wideningOpenStop === true,
  };
  if (typeof context.cardId === 'string') draft.card_id = context.cardId;
  if (typeof context.newStop === 'string' && /^\d+(\.\d+)?$/.test(context.newStop)) {
    draft.new_stop = context.newStop;
  }

  const result = await callApi(request, 'POST', '/v1/nudges', { body: draft });
  if (result.status !== 200) return respond(result);
  const nudges = decodeNudges(result.body);
  if (nudges === null) {
    return Response.json(
      { detail: 'The service sent something this app could not read. Nothing is shown.' },
      { status: 502, headers: { 'cache-control': 'no-store' } },
    );
  }
  const payload: NudgesResponse = { nudges };
  return Response.json(payload, { headers: { 'cache-control': 'no-store' } });
}

function standIn(body: Body): Response {
  const risk = /^\d+$/.test(body.maxLossPaise ?? '') ? BigInt(body.maxLossPaise ?? '0') : 50_000n;
  const base = defaultContext(
    body.instrument ?? 'gold',
    body.side === 'sell' ? 'sell' : 'buy',
    risk,
    new Date(),
    body.source ?? 'manual',
  );
  // The user id is never taken from the body: a nudge reads his own fills and
  // nobody else's, and this is the line that makes that true.
  const context: NudgeContext = { ...base, ...body.context, userId: base.userId };

  const payload: NudgesResponse = { nudges: nudgesFor(context) };
  return Response.json(payload);
}
