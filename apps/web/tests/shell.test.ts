import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('next/headers', () => ({ headers: async () => new Headers() }));

import { apiStateMessage, setupUnfinished } from '../components/api-state';
import { initialOf } from '../components/shell-live';
import { ApiError, apiGet } from '../lib/api/transport';
import { endSessionAndLeave } from '../lib/api/sign-out';

describe('the frame reads who is signed in', () => {
  it('takes the initial from the address, upper case', () => {
    expect(initialOf('vikram@example.com')).toBe('V');
    expect(initialOf('  anita@example.com')).toBe('A');
    expect(initialOf(null)).toBeNull();
    expect(initialOf('')).toBeNull();
  });
});

describe('a screen that refuses', () => {
  it('says staff only for a signed-in trader who opens an admin screen', () => {
    const { title } = apiStateMessage(new ApiError(403, '/v1/admin/health', undefined));
    expect(title).toBe('Staff only');
  });

  it('keeps "sign in" for a real 401, and never says it for a 403 elsewhere', () => {
    expect(apiStateMessage(new ApiError(401, '/v1/limits', undefined)).title).toBe(
      'Sign in to see this',
    );
    expect(apiStateMessage(new ApiError(403, '/v1/limits', undefined)).title).not.toBe(
      'Sign in to see this',
    );
  });
});

describe('a trader who left setup halfway', () => {
  it('is told to finish it, from the refusal the api really sends', async () => {
    vi.stubEnv('FORTITUDE_API_ORIGIN', 'https://api.test');
    vi.stubEnv('FORTITUDE_FIXTURES', '');
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        Response.json(
          { error: { code: 'gate', message: 'x', next_step: 'decide' } },
          { status: 403 },
        ),
      ),
    );
    const error: unknown = await apiGet('/v1/account').catch((e: unknown) => e);
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
    expect(setupUnfinished(error)).toBe(true);
    expect(apiStateMessage(error).title).toBe('Finish setting up first');
  });

  it('leaves every other 403 as it was', () => {
    expect(setupUnfinished(new ApiError(403, '/v1/limits', undefined, 'csrf'))).toBe(false);
  });
});

describe('Sign out', () => {
  const assign = vi.fn();
  afterEach(() => {
    vi.unstubAllGlobals();
    assign.mockReset();
  });

  function stub(status: number | 'down') {
    vi.stubGlobal('window', { location: { assign }, sessionStorage: { clear: vi.fn() } });
    const fetchMock = vi.fn(async () => {
      if (status === 'down') throw new Error('offline');
      return new Response(null, { status });
    });
    vi.stubGlobal('fetch', fetchMock);
    return fetchMock;
  }

  it('posts to the logout route and then lands on sign-in', async () => {
    const fetchMock = stub(204);
    const outcome = await endSessionAndLeave();
    expect(outcome).toEqual({ ok: true });
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe('/api/v1/auth/logout');
    expect(init.method).toBe('POST');
    expect(assign).toHaveBeenCalledWith('/access');
  });

  it('treats an already-ended session as signed out', async () => {
    stub(401);
    expect((await endSessionAndLeave()).ok).toBe(true);
    expect(assign).toHaveBeenCalledWith('/access');
  });

  it('stays put and says so when the api cannot be reached', async () => {
    stub('down');
    const outcome = await endSessionAndLeave();
    expect(outcome.ok).toBe(false);
    expect(assign).not.toHaveBeenCalled();
  });

  it('stays put when the api refuses', async () => {
    stub(500);
    expect((await endSessionAndLeave()).ok).toBe(false);
    expect(assign).not.toHaveBeenCalled();
  });
});
