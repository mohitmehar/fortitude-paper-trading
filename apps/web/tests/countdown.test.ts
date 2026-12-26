import { describe, expect, it } from 'vitest';

import { countdown } from '../lib/chart/countdown';

describe('countdown', () => {
  const now = Date.parse('2026-11-17T10:00:00Z');
  it('says hours and minutes, then minutes alone', () => {
    expect(countdown('2026-11-17T12:10:00Z', now)).toBe('in 2h 10m');
    expect(countdown('2026-11-17T10:45:30Z', now)).toBe('in 45m');
    expect(countdown('2026-11-17T10:00:20Z', now)).toBe('in under a minute');
  });
  it('says days past a day', () => {
    expect(countdown('2026-11-19T13:00:00Z', now)).toBe('in 2d 3h');
  });
  it('says nothing for a time gone or unreadable', () => {
    expect(countdown('2026-11-17T09:00:00Z', now)).toBeNull();
    expect(countdown('not a date', now)).toBeNull();
    expect(countdown(undefined, now)).toBeNull();
    // No clock yet (the server render): no countdown.
    expect(countdown('2026-11-17T12:10:00Z', null)).toBeNull();
  });
});
