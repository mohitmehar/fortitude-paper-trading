import { afterEach, describe, expect, it, vi } from 'vitest';

import { callApi, sameOrigin } from '../lib/server/upstream';

const SECRET = 'x'.repeat(40);

function post(headers: Record<string, string>): Request {
  return new Request('https://app.test/api/v1/cards', {
    method: 'POST',
    headers: { host: 'app.test', ...headers },
  });
}

describe('sameOrigin', () => {
  it('takes our own Origin or a same-origin fetch', () => {
    expect(sameOrigin(post({ origin: 'https://app.test' }), true)).toBe(true);
    expect(sameOrigin(post({ 'sec-fetch-site': 'same-origin' }), true)).toBe(true);
  });

  it('refuses another site, whatever else the request says', () => {
    expect(sameOrigin(post({ origin: 'https://evil.test' }), true)).toBe(false);
    expect(
      sameOrigin(post({ origin: 'https://app.test', 'sec-fetch-site': 'cross-site' }), true),
    ).toBe(false);
    expect(sameOrigin(post({ 'sec-fetch-site': 'same-site' }), true)).toBe(false);
    expect(sameOrigin(post({ origin: 'not a url' }), true)).toBe(false);
  });

  it('refuses a write with a session that says nothing about where it came from', () => {
    expect(sameOrigin(post({}), true)).toBe(false);
    expect(sameOrigin(post({}), false)).toBe(true); // signing in carries no session
  });
});

describe('callApi writes', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  function capture(): Array<{ url: string; headers: Record<string, string> }> {
    const seen: Array<{ url: string; headers: Record<string, string> }> = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init: { headers: Record<string, string> }) => {
        seen.push({ url, headers: init.headers });
        return new Response(JSON.stringify({ csrf: 'c'.repeat(16) }), { status: 200 });
      }),
    );
    return seen;
  }

  it('makes one call, not two, when the api trusts this server (finding 2)', async () => {
    vi.stubEnv('FORTITUDE_API_ORIGIN', 'http://api.test');
    vi.stubEnv('FORTITUDE_PROXY_TOKEN', SECRET);
    const seen = capture();
    await callApi(post({ origin: 'https://app.test', cookie: 's=1' }), 'POST', '/v1/cards', {
      body: {},
    });
    expect(seen.map((s) => s.url)).toEqual(['http://api.test/v1/cards']);
    expect(seen[0]?.headers['x-fortitude-proxy-token']).toBe(SECRET);
    expect(seen[0]?.headers['X-Fortitude-CSRF']).toBeUndefined();
  });

  it('still reads the CSRF value when there is no shared secret', async () => {
    vi.stubEnv('FORTITUDE_API_ORIGIN', 'http://api.test');
    const seen = capture();
    await callApi(post({ origin: 'https://app.test', cookie: 's=1' }), 'POST', '/v1/cards', {
      body: {},
    });
    expect(seen.map((s) => s.url)).toEqual(['http://api.test/v1/me', 'http://api.test/v1/cards']);
    expect(seen[1]?.headers['X-Fortitude-CSRF']).toBe('c'.repeat(16));
  });

  it('never forwards a cross-site write', async () => {
    vi.stubEnv('FORTITUDE_API_ORIGIN', 'http://api.test');
    vi.stubEnv('FORTITUDE_PROXY_TOKEN', SECRET);
    const seen = capture();
    const result = await callApi(
      post({ origin: 'https://evil.test', cookie: 's=1' }),
      'POST',
      '/v1/cards',
      { body: {} },
    );
    expect(result.status).toBe(403);
    expect(seen).toEqual([]);
  });
});
