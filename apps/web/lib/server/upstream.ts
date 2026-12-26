/**
 * The same-origin proxy to the api. **Server only.**
 *
 * Why the browser talks to Next and Next talks to the api, rather than the
 * browser calling FastAPI directly: the session is an `HttpOnly` cookie set for
 * this origin, and a same-origin hop avoids CORS (and the credentialed-CORS
 * allow-list that goes with it) altogether. The cookie is forwarded.
 *
 * **Cross-site writes are refused here**, by what the browser itself says: a
 * write that carries a session must come with an `Origin` of this host or
 * `Sec-Fetch-Site: same-origin`, and one that says it is cross-site is refused
 * whatever else it carries. With `FORTITUDE_PROXY_TOKEN` set the api takes this
 * server's word for that (the shared secret rides on the write), so there is no
 * second call. It used to fetch the CSRF value from `/v1/me` before every write,
 * with the request's own cookie: a forged request carries that cookie too, so
 * the read cost a round trip to the box and protected nothing (system review,
 * 27 Nov 2026, finding 2). Without the secret (local development) the old read
 * is kept, so the api still sees a CSRF value.
 *
 * What it never does: invent a response. A dead api is a 502 with a sentence,
 * an unconfigured one is a 503, and both say so.
 */

import { addClientIp } from './client-ip';
import { deviceLabel } from '../device';
import { apiOrigin } from './origin';

export interface Upstream {
  status: number;
  body: unknown;
  /** `Set-Cookie` lines the api sent, to be passed on to the browser. */
  setCookies: string[];
}

const CSRF_HEADER = 'X-Fortitude-CSRF';

const PROXY_TOKEN_HEADER = 'x-fortitude-proxy-token';

/**
 * Did the browser send this write from our own pages?
 *
 * `Sec-Fetch-Site` is set by the browser and cannot be forged by a page; a
 * value other than `same-origin` (or `none`, a typed URL) is a refusal. A
 * present `Origin` must be this host. A write that carries a session must have
 * one of the two: every browser that can hold our cookie sends at least one, so
 * a request with neither did not come from a page of ours. A write with no
 * session (signing in) is let through on the `Origin` rule alone, as before.
 */
export function sameOrigin(request: Request, hasSession: boolean): boolean {
  const site = request.headers.get('sec-fetch-site');
  if (site !== null && site !== 'same-origin' && site !== 'none') return false;
  const claimed = request.headers.get('origin');
  if (claimed !== null) {
    const host = request.headers.get('x-forwarded-host') ?? request.headers.get('host');
    let claimedHost: string;
    try {
      claimedHost = new URL(claimed).host;
    } catch {
      return false;
    }
    return host !== null && claimedHost === host;
  }
  return !hasSession || site === 'same-origin';
}

function failure(status: number, detail: string): Upstream {
  return { status, body: { detail }, setCookies: [] };
}

function cookieOf(request: Request): string | null {
  return request.headers.get('cookie');
}

async function csrfFor(origin: string, cookie: string): Promise<string | null> {
  try {
    const response = await fetch(`${origin}/v1/me`, {
      headers: { cookie, accept: 'application/json' },
      cache: 'no-store',
    });
    if (!response.ok) return null;
    const body: unknown = await response.json();
    if (typeof body === 'object' && body !== null && 'csrf' in body) {
      const csrf = (body as { csrf: unknown }).csrf;
      return typeof csrf === 'string' && csrf !== '' ? csrf : null;
    }
  } catch {
    // Falls through: no token, no write.
  }
  return null;
}

/**
 * The api's own sentence, whatever shape it came in. `ServiceError` bodies are
 * `{ error: { code, message } }`; FastAPI's own are `{ detail }`.
 */
function normalise(status: number, body: unknown): unknown {
  if (status < 400 || typeof body !== 'object' || body === null) return body;
  const record = body as Record<string, unknown>;
  if (typeof record.detail === 'string') return body;
  const error = record.error;
  if (typeof error === 'object' && error !== null) {
    const message = (error as Record<string, unknown>).message;
    if (typeof message === 'string') return { ...record, detail: message };
  }
  return body;
}

export async function callApi(
  request: Request,
  method: 'GET' | 'POST' | 'PUT' | 'DELETE',
  path: string,
  options: { query?: URLSearchParams; body?: unknown } = {},
): Promise<Upstream> {
  const origin = apiOrigin();
  if (origin === null) {
    return failure(503, 'This build is not connected to the service.');
  }
  const cookie = cookieOf(request);
  const headers: Record<string, string> = { accept: 'application/json' };
  if (cookie) headers.cookie = cookie;
  const channel = request.headers.get('x-fortitude-channel');
  if (channel) headers['x-fortitude-channel'] = channel;
  addClientIp(request, headers);
  // Without this the api records this server ("node") as the trader's device.
  // A session is made on sign-in, so there the user agent goes as a short
  // label the api can keep whole; everywhere else it goes as it came.
  const agent = request.headers.get('user-agent');
  if (agent) headers['user-agent'] = path.startsWith('/v1/auth/') ? deviceLabel(agent) : agent;

  if (method !== 'GET') {
    // A write is a write: refuse a cross-site one here, before it costs a hop.
    if (!sameOrigin(request, cookie !== null)) {
      return failure(403, 'That request did not come from this app.');
    }
    // The public sign-in calls carry no session and need no token. Signing out
    // is the one /v1/auth/ call that has a session, and the api wants its token.
    if (cookie && (!path.startsWith('/v1/auth/') || path === '/v1/auth/logout')) {
      const secret = process.env.FORTITUDE_PROXY_TOKEN;
      if (secret) {
        // The same-origin check above is the protection; this tells the api so.
        headers[PROXY_TOKEN_HEADER] = secret;
      } else {
        const csrf = await csrfFor(origin, cookie);
        if (csrf === null) return failure(401, 'You are signed out. Sign in again.');
        headers[CSRF_HEADER] = csrf;
      }
    }
    if (options.body !== undefined) headers['content-type'] = 'application/json';
  }

  const search = options.query?.toString();
  let response: Response;
  try {
    response = await fetch(`${origin}${path}${search ? `?${search}` : ''}`, {
      method,
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      cache: 'no-store',
      redirect: 'manual',
    });
  } catch {
    return failure(502, 'The service could not be reached. Try again shortly.');
  }

  let body: unknown = null;
  const text = await response.text();
  if (text !== '') {
    try {
      body = JSON.parse(text);
    } catch {
      body = null;
    }
  }
  return {
    status: response.status,
    body: normalise(response.status, body),
    setCookies: response.headers.getSetCookie(),
  };
}

export function respond(result: Upstream): Response {
  const headers = new Headers({ 'cache-control': 'no-store' });
  for (const line of result.setCookies) headers.append('set-cookie', line);
  if (result.status === 204 || result.status === 205) {
    return new Response(null, { status: result.status, headers });
  }
  headers.set('content-type', 'application/json');
  return new Response(JSON.stringify(result.body ?? {}), { status: result.status, headers });
}

/**
 * A file the api serves (a CSV export), passed through as bytes.
 *
 * `callApi` reads every answer as JSON, which is right for the screens and
 * wrong for a download: a CSV would arrive as `{}`. This is GET only, carries
 * the session cookie and nothing else, and keeps the api's content type and
 * file name. An error answer is passed on as the api sent it.
 */
export async function proxyFile(
  request: Request,
  path: string,
  query?: URLSearchParams,
): Promise<Response> {
  const origin = apiOrigin();
  if (origin === null) {
    return Response.json(
      { detail: 'This build is not connected to the service.' },
      { status: 503 },
    );
  }
  const headers: Record<string, string> = {};
  const cookie = cookieOf(request);
  if (cookie) headers.cookie = cookie;
  addClientIp(request, headers);
  const search = query?.toString();
  let response: Response;
  try {
    response = await fetch(`${origin}${path}${search ? `?${search}` : ''}`, {
      headers,
      cache: 'no-store',
      redirect: 'manual',
    });
  } catch {
    return Response.json(
      { detail: 'The service could not be reached. Try again shortly.' },
      { status: 502 },
    );
  }
  const out = new Headers({ 'cache-control': 'no-store' });
  for (const name of ['content-type', 'content-disposition']) {
    const value = response.headers.get(name);
    if (value !== null) out.set(name, value);
  }
  return new Response(await response.arrayBuffer(), { status: response.status, headers: out });
}
