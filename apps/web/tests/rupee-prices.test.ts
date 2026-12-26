import { afterEach, describe, expect, it, vi } from 'vitest';

import type { PreviewDraft } from '../lib/contracts';
import { roundDiv, rupeesToPrice } from '../lib/server/prices';
import { buildCard, isFailure } from '../lib/server/trade-api';

/**
 * Rule 1 on the ticket: the stop, the target and a limit's price are typed in
 * rupees per unit. The browser sends the rupees as text; the server turns them
 * into the dollar price the engine takes, at the api's own rate (its mark in
 * rupees over its mark in dollars), snapped to the tick. The browser never
 * multiplies a rupee figure.
 */

describe('rupeesToPrice', () => {
  // A mark of $3,850 that the api prices at ₹3,46,500 (₹90 a dollar).
  const MARK = '3850';
  const MARK_PAISE = '34650000';

  it('turns rupees per unit into dollars at the api’s rate', () => {
    expect(rupeesToPrice(34_200_000n, MARK, MARK_PAISE, '0.01')).toBe('3800');
    expect(rupeesToPrice(36_216_630n, MARK, MARK_PAISE, '0.01')).toBe('4024.07');
  });

  it('snaps to the tick, half away from zero', () => {
    // ₹3,42,001 is $3,800.0111…, which is $3,800.01 on a one-cent tick.
    expect(rupeesToPrice(34_200_100n, MARK, MARK_PAISE, '0.01')).toBe('3800.01');
    expect(rupeesToPrice(34_200_100n, MARK, MARK_PAISE, '1')).toBe('3800');
  });

  it('refuses without a usable rate or a positive figure', () => {
    expect(rupeesToPrice(34_200_000n, MARK, '0', '0.01')).toBeNull();
    expect(rupeesToPrice(34_200_000n, 'x', MARK_PAISE, '0.01')).toBeNull();
    expect(rupeesToPrice(0n, MARK, MARK_PAISE, '0.01')).toBeNull();
  });
});

describe('roundDiv', () => {
  it('rounds half away from zero, either sign', () => {
    expect(roundDiv(5n, 2n)).toBe(3n);
    expect(roundDiv(-5n, 2n)).toBe(-3n);
    expect(roundDiv(4n, 3n)).toBe(1n);
    expect(roundDiv(-4n, 3n)).toBe(-1n);
  });
});

const INSTRUMENTS = {
  instruments: [
    {
      symbol: 'XAUTUSD',
      display_name: 'Gold',
      tick_size: '0.01',
      market_open: true,
      shut_note: null,
      mark: '3850',
      mark_age_seconds: 1,
      mark_paise: 34650000,
    },
  ],
};

let sent: Record<string, unknown>[] = [];

function api(instruments: unknown = INSTRUMENTS): void {
  sent = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (String(url).includes('/v1/instruments')) {
        return new Response(JSON.stringify(instruments), { status: 200 });
      }
      if (typeof init?.body === 'string') {
        sent.push(JSON.parse(init.body) as Record<string, unknown>);
      }
      // Not a card: the test reads what was sent, not what came back.
      return new Response(JSON.stringify({}), { status: 200 });
    }),
  );
}

const request = () => new Request('http://localhost/api/v1/cards/preview', { method: 'POST' });

const BASE: PreviewDraft = {
  instrument: 'gold',
  side: 'buy',
  maxLossPaise: '50000',
  leverage: 3,
  orderType: 'market',
};

afterEach(() => vi.unstubAllGlobals());

describe('a rupee stop, target and limit price reach the engine in dollars', () => {
  it('converts each one on the server', async () => {
    api();
    await buildCard(request(), {
      ...BASE,
      orderType: 'limit',
      stopRupees: '342000',
      targetRupees: '362166.30',
      entryRupees: '346500',
    });
    expect(sent).toHaveLength(1);
    expect(sent[0]!.stop).toBe('3800');
    expect(sent[0]!.target).toBe('4024.07');
    expect(sent[0]!.entry).toBe('3850');
  });

  it('prefers the rupees over a dollar price sent alongside', async () => {
    api();
    await buildCard(request(), { ...BASE, stop: '3000', stopRupees: '342000' });
    expect(sent[0]!.stop).toBe('3800');
  });

  it('refuses rupees it cannot read, and calls the card builder not at all', async () => {
    api();
    const card = await buildCard(request(), { ...BASE, stopRupees: '3,42,000' });
    expect(isFailure(card)).toBe(true);
    if (isFailure(card)) expect(card.failure.status).toBe(422);
    expect(sent).toHaveLength(0);
  });

  it('fails closed without a rupee rate from the api', async () => {
    api({
      instruments: [{ ...INSTRUMENTS.instruments[0], mark_paise: null }],
    });
    const card = await buildCard(request(), { ...BASE, stopRupees: '342000' });
    expect(isFailure(card)).toBe(true);
    expect(sent).toHaveLength(0);
  });

  it('still needs a stop, in one form or the other', async () => {
    api();
    const card = await buildCard(request(), BASE);
    expect(isFailure(card)).toBe(true);
    expect(sent).toHaveLength(0);
  });
});
