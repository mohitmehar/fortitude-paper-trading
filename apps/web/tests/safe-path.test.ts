import { describe, expect, it } from 'vitest';

import { safeApiPath } from '../lib/server/safe-path';

function url(path: string): string {
  return `https://fortitude.example/api/v1/${path}`;
}

describe('safeApiPath', () => {
  it('passes an ordinary path through', () => {
    expect(safeApiPath(['positions', 'abc-123'], url('positions/abc-123'))).toBe(
      '/v1/positions/abc-123',
    );
  });

  it('refuses dot segments', () => {
    expect(safeApiPath(['me', '..', 'admin'], url('me/../admin'))).toBeNull();
    expect(safeApiPath(['.', 'me'], url('./me'))).toBeNull();
  });

  it('refuses a segment that decoded into a slash or backslash', () => {
    expect(safeApiPath(['me/../admin'], url('me%2F..%2Fadmin'))).toBeNull();
    expect(safeApiPath(['me\\admin'], url('me%5Cadmin'))).toBeNull();
  });

  it('refuses encoded dots, slashes and backslashes in the raw path, any case', () => {
    for (const raw of ['%2e%2e/admin', '%2E%2E/admin', 'a%2fb', 'a%2Fb', 'a%5cb', 'a%5Cb']) {
      expect(safeApiPath(['x'], url(raw))).toBeNull();
    }
  });

  it('refuses an empty segment', () => {
    expect(safeApiPath(['me', ''], url('me/'))).toBeNull();
  });
});
