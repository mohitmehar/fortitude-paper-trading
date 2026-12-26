import { NextResponse, type NextRequest } from 'next/server';

import { resolveInstrumentId } from './lib/instruments';

/**
 * Who may see what, before a page renders.
 *
 * - `/` sends a signed-out visitor to sign-in (`/access`, S01) and a signed-in
 *   one to `/home`.
 * - `/invite/<code>`, the link an approval emails, opens the same conversation
 *   with the invite.
 * - Short or old addresses land on the screen they mean: `/trade` opens the
 *   ticket, `/calendar` the week's calendar (it lives on News), and
 *   `/trade/chart/oil` the crude chart, not a 404.
 * - Every signed-in screen needs a session cookie; without one the visit goes
 *   to `/access?next=<where he was going>`.
 *
 * This checks that a session cookie is present, not that it is valid: the api
 * is the only judge of that, and a stale cookie gets a 401 from it, which the
 * screens and `/access` already handle. With `FORTITUDE_FIXTURES=1` (the
 * stand-in build, never prod) there is no sign-in to send anyone to, so only
 * `/` is redirected.
 */

// The api's default `session_cookie_name`. Assumption: production keeps it.
const SESSION_COOKIE = process.env.FORTITUDE_SESSION_COOKIE ?? 'ftd_session';

export function proxy(request: NextRequest): NextResponse {
  const { pathname } = request.nextUrl;
  const signedIn = request.cookies.has(SESSION_COOKIE);
  const to = (path: string, query?: Record<string, string>) => {
    const url = request.nextUrl.clone();
    url.pathname = path;
    url.search = query ? `?${new URLSearchParams(query).toString()}` : '';
    return NextResponse.redirect(url);
  };

  const invite = /^\/invite\/([^/]+)\/?$/.exec(pathname);
  if (invite) return to('/access', { invite: decodeURIComponent(invite[1]) });

  // The manifest, icons and other files: public, so the PWA can install.
  if (/\.[a-z0-9]+$/i.test(pathname)) return NextResponse.next();

  // Where a screen lives is a fact of the app, so these hold signed in or out
  // (a signed-out visitor is then sent to sign-in for the real address).
  if (pathname === '/trade' || pathname === '/trade/') return to('/trade/ticket');
  if (pathname === '/calendar' || pathname === '/calendar/') {
    const url = request.nextUrl.clone();
    url.pathname = '/news';
    url.hash = 'news-calendar';
    return NextResponse.redirect(url);
  }
  const chart = /^\/trade\/chart\/([^/]+)\/?$/.exec(pathname);
  if (chart) {
    const id = resolveInstrumentId(decodeURIComponent(chart[1]));
    if (id !== null && id !== chart[1]) {
      const url = request.nextUrl.clone();
      url.pathname = `/trade/chart/${id}`;
      return NextResponse.redirect(url);
    }
  }

  if (process.env.FORTITUDE_FIXTURES === '1') {
    return pathname === '/' ? to('/home') : NextResponse.next();
  }
  if (pathname === '/') return to(signedIn ? '/home' : '/access');
  if (pathname === '/access' || pathname.startsWith('/access/')) return NextResponse.next();
  if (!signedIn) return to('/access', { next: `${pathname}${request.nextUrl.search}` });
  return NextResponse.next();
}

export const config = {
  // Pages only: not the api proxy or Next's own files. Files with a dot (the
  // manifest, icons) are let through in `proxy` itself: a dotted pattern here
  // silently matched nothing under Next 16.4.
  matcher: ['/((?!api/|_next/).*)'],
};
