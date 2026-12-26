import { afterEach, describe, expect, it, vi } from 'vitest';

import { GET } from '@/app/api/v1/indicators/route';
import { decodeIndicators } from '../lib/server/indicators-api';

/**
 * `/api/v1/indicators` forwards to the api's
 * `/v1/instruments/{symbol}/indicators` when the real api is configured, and
 * answers from the fixture only under `FORTITUDE_FIXTURES=1`. Either way it
 * computes nothing (D7).
 */

const ORIGIN = 'http://api.test';

const apiBody = {
  symbol: 'XAUTUSD',
  interval: '1h',
  range: '1mo',
  status: 'ok',
  indicator_version: '1.1.0',
  times: ['2026-11-02T00:00:00Z', '2026-11-02T01:00:00Z', '2026-11-02T02:00:00Z'],
  series: {
    sma20: [null, null, '4012.5000000000'],
    rsi14: [null, '55.1234567890', '61.0000000000'],
  },
  unavailable: ['wobble'],
};

function stubApi(status: number, body: unknown): ReturnType<typeof vi.fn> {
  const fetchMock = vi.fn(async () => new Response(JSON.stringify(body), { status }));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function ask(query: string): Promise<Response> {
  return GET(
    new Request(`http://127.0.0.1:3000/api/v1/indicators?${query}`, {
      headers: { cookie: 'ftd_session=abc' },
    }),
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe('the indicators route, against the real api', () => {
  it('forwards to the api with the candles route interval and range, and the cookie', async () => {
    vi.stubEnv('FORTITUDE_API_ORIGIN', ORIGIN);
    const fetchMock = stubApi(200, apiBody);

    const response = await ask('symbol=gold&resolution=1h&names=sma20,rsi14,wobble');

    expect(response.status).toBe(200);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    const called = new URL(url);
    expect(`${called.origin}${called.pathname}`).toBe(
      `${ORIGIN}/v1/instruments/XAUTUSD/indicators`,
    );
    expect(called.searchParams.get('interval')).toBe('1h');
    // The same range `/api/v1/candles` asks for at 1h, so the bars are the same bars.
    expect(called.searchParams.get('range')).toBe('1mo');
    expect(called.searchParams.get('names')).toBe('sma20,rsi14,wobble');
    expect((init.headers as Record<string, string>).cookie).toBe('ftd_session=abc');

    const body = await response.json();
    expect(body).toEqual({
      symbol: 'gold',
      resolution: '1h',
      indicatorVersion: '1.1.0',
      series: { sma20: [null, null, 4012.5], rsi14: [null, 55.123456789, 61] },
      unavailable: ['wobble'],
      times: [1793577600, 1793581200, 1793584800],
    });
  });

  it('does not answer from the fixture when the api is configured', async () => {
    vi.stubEnv('FORTITUDE_API_ORIGIN', ORIGIN);
    stubApi(503, { error: { code: 'trading_unavailable', message: 'Not available.' } });
    const response = await ask('symbol=gold&resolution=1m');
    expect(response.status).toBe(503);
    expect(await response.json()).toMatchObject({ detail: 'Not available.' });
  });

  it('is a 502, never a series, when the answer does not decode', async () => {
    vi.stubEnv('FORTITUDE_API_ORIGIN', ORIGIN);
    stubApi(200, { ...apiBody, series: { sma20: [1, 2, 3] } });
    expect((await ask('symbol=gold&resolution=1h')).status).toBe(502);
  });

  it('refuses an unknown instrument or timeframe without calling the api', async () => {
    vi.stubEnv('FORTITUDE_API_ORIGIN', ORIGIN);
    const fetchMock = stubApi(200, apiBody);
    expect((await ask('symbol=nope&resolution=1h')).status).toBe(404);
    expect((await ask('symbol=gold&resolution=2m')).status).toBe(404);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe('the indicators route, on stand-ins', () => {
  it('answers from the fixture under FORTITUDE_FIXTURES=1 and calls nothing', async () => {
    vi.stubEnv('FORTITUDE_FIXTURES', '1');
    const fetchMock = stubApi(500, {});
    const response = await ask('symbol=gold&resolution=1m&names=sma20');
    expect(response.status).toBe(200);
    const body = await response.json();
    expect(body.series.sma20.length).toBeGreaterThan(100);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe('decoding the api answer', () => {
  it('needs every series to be as long as the times', () => {
    expect(decodeIndicators(apiBody, 'gold', '1h')).not.toBeNull();
    expect(decodeIndicators({ ...apiBody, series: { sma20: [null] } }, 'gold', '1h')).toBeNull();
    expect(decodeIndicators({ ...apiBody, times: ['soon'] }, 'gold', '1h')).toBeNull();
    expect(decodeIndicators('nope', 'gold', '1h')).toBeNull();
  });
});
