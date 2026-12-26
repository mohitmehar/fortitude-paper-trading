/**
 * One way in and out of the api, for server components.
 *
 * Every path is checked against the generated client: `ApiPath` is
 * `keyof paths` from `lib/api/schema.d.ts`, so a route that the api does not
 * serve - or one renamed out from under us - is a compile error rather than a
 * 404 a trader finds. The path *template* is what is checked ("/v1/orders/
 * {order_ref}/why"); `params` fills it in, encoded.
 *
 * Responses are **not** typed by the generator and cannot be. Every route in
 * `routes.py`, `routes_reporting.py` and `routes_trader.py` is annotated
 * `-> dict[str, Any]`, which FastAPI records as a bare object, so the generated
 * response type is `{ [key: string]: unknown }`. That is honest rather than
 * useless: `unknown` is exactly what a decoder in `lib/api/decode/` wants, and
 * there is no `any` anywhere between the socket and a screen. Filed in
 * `docs/schema-requests/module-4.md` section 11 - the day the api carries
 * response models, these decoders can go.
 *
 * Where it points. The real api (`lib/server/origin.ts`), unless
 * `FORTITUDE_FIXTURES=1` asks for the app's own stand-ins by name. There is no
 * silent fallback: an api that is down is an `ApiUnreachable`, and the screen
 * says so.
 */

import { headers } from 'next/headers';

import { apiOrigin, fixturesOn } from '../server/origin';
import type { paths } from './schema';
import { unstable_rethrow } from 'next/navigation';

export type ApiPath = keyof paths;

/** The api answered, and said no. `status` is its own. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly path: string,
    /** The api's own sentence, when it sent one. Shown to the trader as-is. */
    readonly detail: string | undefined,
    /** The api's code for the refusal, e.g. `gate`: his setup is unfinished. */
    readonly code?: string,
  ) {
    super(`${path} answered ${status}${detail ? `: ${detail}` : ''}`);
    this.name = 'ApiError';
  }

  /**
   * 503: the api is up and is telling us a part of it is not wired.
   *
   * `/v1/rules/readback` answers this by design in this build - reading a
   * plain-words rule is a model call and the api holds no model key, so
   * `UnavailableRules` refuses with the sentence in `fortitude_api.copy`. The
   * screen shows that refusal; it must never show a read-back instead.
   */
  get unavailable(): boolean {
    return this.status === 503;
  }

  /** Nobody is signed in. Every trader route needs a session. */
  get unauthenticated(): boolean {
    return this.status === 401 || this.status === 403;
  }
}

/** The api could not be reached at all: not running, or the wrong origin. */
export class ApiUnreachable extends Error {
  constructor(
    readonly path: string,
    readonly cause: unknown,
  ) {
    super(`${path} could not be reached`);
    this.name = 'ApiUnreachable';
  }
}

export type PathParams = Readonly<Record<string, string>>;
export type QueryParams = Readonly<Record<string, string | number | undefined>>;

function fill(template: string, params: PathParams): string {
  return template.replace(/\{(\w+)\}/g, (_whole, key: string) => {
    const value = params[key];
    if (value === undefined) {
      throw new Error(`${template} needs a ${key}`);
    }
    return encodeURIComponent(value);
  });
}

function search(query: QueryParams | undefined): string {
  if (!query) return '';
  const out = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined) out.set(key, String(value));
  }
  const text = out.toString();
  return text ? `?${text}` : '';
}

/**
 * Where the api is. The screens read Postgres through it; they read the
 * stand-ins this app serves itself only when `FORTITUDE_FIXTURES=1`.
 */
async function baseUrl(): Promise<string> {
  // Read the request before anything here can fail. A read that threw before
  // touching the request let the build prerender the page as static, with
  // "Cannot reach the server" baked in for every trader: Vercel's build did
  // not have FORTITUDE_API_ORIGIN (turbo.json did not pass it), so this threw
  // first and the page never became dynamic. An api read is per-request, always.
  const incoming = await headers();
  if (!fixturesOn()) {
    const origin = apiOrigin();
    if (origin !== null) return origin;
    // No api and no request for stand-ins: say so. Never answer from invention.
    throw new ApiUnreachable('the api origin', new Error('FORTITUDE_API_ORIGIN is not set'));
  }
  // The app's own stand-ins, because FORTITUDE_FIXTURES=1 asked for them. A
  // server component has no relative fetch, so the origin comes off the
  // request it is rendering.
  const host = incoming.get('x-forwarded-host') ?? incoming.get('host') ?? '127.0.0.1:3000';
  const scheme = incoming.get('x-forwarded-proto') ?? 'http';
  return `${scheme}://${host}/api`;
}

/** True when the screens are reading the real api rather than a stand-in. */
export function readingRealApi(): boolean {
  return !fixturesOn() && apiOrigin() !== null;
}

/**
 * The session travels as the cookie the browser sent us.
 *
 * A server component has no cookie jar of its own: `routes.py` reads the
 * session cookie and the CSRF header off the request, so a server-side read
 * has to carry the trader's own cookie or it is nobody. Reads need no CSRF
 * header - `PushOriginGuard` only refuses state-changing requests - so nothing
 * here can change anything, which is what rule 15 wants of a screen a push can
 * open anyway.
 */
async function sessionHeaders(): Promise<HeadersInit> {
  const incoming = await headers();
  const cookie = incoming.get('cookie');
  return cookie ? { cookie, accept: 'application/json' } : { accept: 'application/json' };
}

async function refusalOf(response: Response): Promise<{ detail?: string; code?: string }> {
  try {
    const body: unknown = await response.json();
    if (typeof body === 'object' && body !== null && 'error' in body) {
      const error = (body as { error: unknown }).error;
      if (typeof error === 'object' && error !== null && 'code' in error) {
        const code = (error as { code: unknown }).code;
        if (typeof code === 'string') return { code };
      }
    }
    if (typeof body === 'object' && body !== null && 'detail' in body) {
      const detail = (body as { detail: unknown }).detail;
      if (typeof detail === 'string') return { detail };
      if (typeof detail === 'object' && detail !== null && 'message' in detail) {
        const message = (detail as { message: unknown }).message;
        if (typeof message === 'string') return { detail: message };
      }
    }
  } catch {
    // A body that is not JSON tells the trader nothing; the status does.
  }
  return {};
}

export interface GetOptions {
  path: PathParams;
  query: QueryParams;
}

/**
 * Read one route. Returns the body as `unknown`, for a decoder to narrow.
 *
 * `cache: 'no-store'`: a balance, a limit or an alert that a page cached is a
 * figure a trader could act on and be wrong about.
 */
export async function apiGet(
  template: ApiPath,
  options: Partial<GetOptions> = {},
): Promise<unknown> {
  const base = await baseUrl();
  const url = `${base}${fill(template, options.path ?? {})}${search(options.query)}`;
  let response: Response;
  try {
    response = await fetch(url, {
      cache: 'no-store',
      headers: await sessionHeaders(),
    });
  } catch (cause) {
    unstable_rethrow(cause);
    // The one place a server-side read can fail without the api answering, so
    // say why in the function log. Path template and error text only: never
    // the cookie, the query or a body.
    const inner = cause instanceof Error ? cause.cause : undefined;
    console.error(
      'api read unreachable',
      template,
      cause instanceof Error ? `${cause.name}: ${cause.message}` : String(cause),
      inner instanceof Error ? `${inner.name}: ${inner.message}` : '',
    );
    throw new ApiUnreachable(template, cause);
  }
  if (!response.ok) {
    const { detail, code } = await refusalOf(response);
    throw new ApiError(response.status, template, detail, code);
  }
  return response.json();
}
