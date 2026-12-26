import { fixturesOn } from '@/lib/server/origin';
import { safeApiPath } from '@/lib/server/safe-path';
import { callApi, respond } from '@/lib/server/upstream';
import { standIn } from '@/lib/server/wire';

/**
 * Every `/api/v1/...` call the browser makes that has no handler of its own.
 *
 * **Default: a same-origin proxy to the api** (`lib/server/upstream.ts`). The
 * session cookie rides along, the CSRF header is added server-side, and the
 * api's status and sentence come back untouched. The browser never needs to
 * know where the api lives or to be let past CORS.
 *
 * **Only with `FORTITUDE_FIXTURES=1`: the stand-in** (`lib/server/wire/`),
 * which answers in the api's shape from invented data so the screens that have
 * no data behind them yet can be walked through. It is chosen by name. It is
 * never what happens when the api is down - that is a 502 that says so.
 *
 * A path the stand-in does not know answers 404 rather than an empty object,
 * because a screen that renders a blank where an endpoint is missing is the
 * failure nobody notices.
 */

type Params = { params: Promise<{ path: string[] }> };
type Method = 'GET' | 'POST' | 'PUT' | 'DELETE';

async function readJson(request: Request): Promise<{ ok: true; body: unknown } | { ok: false }> {
  const text = await request.text();
  if (text === '') return { ok: true, body: undefined };
  try {
    return { ok: true, body: JSON.parse(text) };
  } catch {
    return { ok: false };
  }
}

async function answer(
  request: Request,
  params: Params['params'],
  method: Method,
): Promise<Response> {
  const { path } = await params;
  const url = new URL(request.url);
  const apiPath = safeApiPath(path, request.url);
  if (apiPath === null) {
    return Response.json(
      { detail: 'That address is not one this app uses.' },
      { status: 400, headers: { 'cache-control': 'no-store' } },
    );
  }

  const parsed =
    method === 'GET' || method === 'DELETE'
      ? { ok: true as const, body: undefined }
      : await readJson(request);
  if (!parsed.ok) {
    return Response.json({ detail: 'That could not be read.' }, { status: 400 });
  }

  if (fixturesOn()) {
    if (method !== 'GET' && method !== 'POST') {
      return Response.json(
        { detail: 'This endpoint is not wired in this build.' },
        { status: 404, headers: { 'cache-control': 'no-store' } },
      );
    }
    const result = standIn(method, apiPath, url.searchParams, parsed.body);
    if (result === undefined) {
      return Response.json(
        { detail: 'This endpoint is not wired in this build.' },
        { status: 404, headers: { 'cache-control': 'no-store' } },
      );
    }
    return Response.json(result.body, {
      status: result.status,
      headers: { 'cache-control': 'no-store' },
    });
  }

  return respond(
    await callApi(request, method, apiPath, { query: url.searchParams, body: parsed.body }),
  );
}

export function GET(request: Request, context: Params): Promise<Response> {
  return answer(request, context.params, 'GET');
}
export function POST(request: Request, context: Params): Promise<Response> {
  return answer(request, context.params, 'POST');
}
export function PUT(request: Request, context: Params): Promise<Response> {
  return answer(request, context.params, 'PUT');
}
export function DELETE(request: Request, context: Params): Promise<Response> {
  return answer(request, context.params, 'DELETE');
}
