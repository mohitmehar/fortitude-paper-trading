import { afterEach, describe, expect, it, vi } from 'vitest';

import { addClientIp } from '../lib/server/client-ip';
import { callApi } from '../lib/server/upstream';

const SECRET = 'x'.repeat(40);

function req(headers: Record<string, string>): Request {
  return new Request('http://localhost/api/v1/auth/otp/send', { method: 'POST', headers });
}

describe('addClientIp', () => {
  afterEach(() => vi.unstubAllEnvs());

  it('sends neither header when the variable is unset', () => {
    const out: Record<string, string> = {};
    addClientIp(req({ 'x-forwarded-for': '198.51.100.1' }), out);
    expect(out).toEqual({});
  });

  it('sends the pair, taking the first hop of x-forwarded-for', () => {
    vi.stubEnv('FORTITUDE_PROXY_TOKEN', SECRET);
    const out: Record<string, string> = {};
    addClientIp(req({ 'x-forwarded-for': '198.51.100.1, 10.0.0.2' }), out);
    expect(out).toEqual({
      'x-fortitude-client-ip': '198.51.100.1',
      'x-fortitude-proxy-token': SECRET,
    });
  });

  it('prefers x-vercel-forwarded-for, then x-real-ip', () => {
    vi.stubEnv('FORTITUDE_PROXY_TOKEN', SECRET);
    const a: Record<string, string> = {};
    addClientIp(
      req({
        'x-vercel-forwarded-for': '198.51.100.9',
        'x-real-ip': '198.51.100.8',
        'x-forwarded-for': '198.51.100.7',
      }),
      a,
    );
    expect(a['x-fortitude-client-ip']).toBe('198.51.100.9');
    const b: Record<string, string> = {};
    addClientIp(req({ 'x-real-ip': '198.51.100.8', 'x-forwarded-for': '198.51.100.7' }), b);
    expect(b['x-fortitude-client-ip']).toBe('198.51.100.8');
  });

  it('sends nothing when no address is known', () => {
    vi.stubEnv('FORTITUDE_PROXY_TOKEN', SECRET);
    const out: Record<string, string> = {};
    addClientIp(req({}), out);
    expect(out).toEqual({});
  });
});

describe('callApi', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it('forwards the pair to the api only when the variable is set', async () => {
    vi.stubEnv('FORTITUDE_API_ORIGIN', 'http://api.test');
    const seen: Array<Record<string, string>> = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init: { headers: Record<string, string> }) => {
        seen.push(init.headers);
        return new Response('{}', { status: 200 });
      }),
    );
    const request = req({ 'x-forwarded-for': '198.51.100.1, 10.0.0.2' });
    await callApi(request, 'POST', '/v1/auth/otp/send', { body: {} });
    expect(seen[0]?.['x-fortitude-client-ip']).toBeUndefined();
    vi.stubEnv('FORTITUDE_PROXY_TOKEN', SECRET);
    await callApi(request, 'POST', '/v1/auth/otp/send', { body: {} });
    expect(seen[1]?.['x-fortitude-client-ip']).toBe('198.51.100.1');
    expect(seen[1]?.['x-fortitude-proxy-token']).toBe(SECRET);
  });
});
