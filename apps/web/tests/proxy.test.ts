import { NextRequest } from 'next/server';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { proxy } from '../proxy';

/** Where `proxy` sends a request, or null when it lets it through. */
function sendsTo(path: string, signedIn: boolean): string | null {
  const request = new NextRequest(`http://127.0.0.1:3000${path}`, {
    headers: signedIn ? { cookie: 'ftd_session=abc' } : {},
  });
  const location = proxy(request).headers.get('location');
  if (location === null) return null;
  const url = new URL(location);
  return `${url.pathname}${url.search}${url.hash}`;
}

describe('proxy', () => {
  afterEach(() => vi.unstubAllEnvs());

  it('sends / to sign-in when signed out and home when signed in', () => {
    expect(sendsTo('/', false)).toBe('/access');
    expect(sendsTo('/', true)).toBe('/home');
  });

  it('keeps signed-in screens behind a session', () => {
    expect(sendsTo('/positions', false)).toBe('/access?next=%2Fpositions');
    expect(sendsTo('/trade/card?instrument=gold', false)).toBe(
      '/access?next=%2Ftrade%2Fcard%3Finstrument%3Dgold',
    );
    expect(sendsTo('/positions', true)).toBeNull();
  });

  it('lets sign-in itself through, signed in or not', () => {
    expect(sendsTo('/access', false)).toBeNull();
    expect(sendsTo('/access', true)).toBeNull();
  });

  it('leaves files such as the manifest public', () => {
    expect(sendsTo('/manifest.webmanifest', false)).toBeNull();
  });

  it('opens an emailed invite link in the conversation', () => {
    expect(sendsTo('/invite/abc.def', false)).toBe('/access?invite=abc.def');
  });

  it('sends short addresses to the screen they mean', () => {
    expect(sendsTo('/trade', true)).toBe('/trade/ticket');
    expect(sendsTo('/calendar', true)).toBe('/news#news-calendar');
    expect(sendsTo('/trade/chart/oil', true)).toBe('/trade/chart/crude');
  });

  it('leaves real chart addresses and unknown ones alone', () => {
    expect(sendsTo('/trade/chart/crude', true)).toBeNull();
    expect(sendsTo('/trade/chart/gold', true)).toBeNull();
    expect(sendsTo('/trade/chart/nonsense', true)).toBeNull();
  });

  it('has no sign-in to send anyone to in the stand-in build', () => {
    vi.stubEnv('FORTITUDE_FIXTURES', '1');
    expect(sendsTo('/', false)).toBe('/home');
    expect(sendsTo('/positions', false)).toBeNull();
  });
});
