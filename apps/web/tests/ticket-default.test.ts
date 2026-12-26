import { describe, expect, it } from 'vitest';

import { pickTicketDefault } from '../lib/ticket-default';

const open = (o: Record<string, boolean>) => new Map(Object.entries(o));

describe('the ticket opens on a market he can trade now', () => {
  it('skips a shut market, even when it comes first', () => {
    const r = pickTicketDefault(open({ XAUTUSD: false, SLVONUSD: true, OILUSD: true }), new Set());
    expect(r).toEqual({ id: 'silver', none: false, why: null });
  });

  it('skips a market he already holds', () => {
    const r = pickTicketDefault(open({ XAUTUSD: true, SLVONUSD: true }), new Set(['XAUTUSD']));
    expect(r.id).toBe('silver');
    expect(r.none).toBe(false);
  });

  it('says so when every open market is held', () => {
    const r = pickTicketDefault(open({ XAUTUSD: true, SLVONUSD: false }), new Set(['XAUTUSD']));
    expect(r.none).toBe(true);
    expect(r.why).toBe('all_held');
  });

  it('says so when nothing is open', () => {
    const r = pickTicketDefault(open({ XAUTUSD: false }), new Set());
    expect(r).toMatchObject({ none: true, why: 'all_shut' });
  });

  it('keeps the old rule, and claims nothing, when the markets cannot be read', () => {
    const r = pickTicketDefault(null, new Set(['XAUTUSD']));
    expect(r.none).toBe(false);
    expect(r.id).toBe('silver');
  });
});
