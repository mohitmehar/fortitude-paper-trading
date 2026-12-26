import { afterEach, describe, expect, it, vi } from 'vitest';

import { decodeCard } from '../lib/api/decode/trade';
import { buildCard, isFailure, toPreview } from '../lib/server/trade-api';
import type { PreviewDraft } from '../lib/contracts';

/**
 * A set-price entry reaches the engine (T14). The api's `POST /v1/cards` takes
 * `entry` as a limit at exactly that price, snapped to the tick and never
 * worse; without one the card is built at the live price. Until this change
 * the proxy dropped the entry and placed every order at the live price.
 *
 * The api has no trigger price, time in force or post-only/reduce-only, so a
 * draft that asks for one is refused in one sentence rather than quietly
 * placed as something else.
 */

const CARD = {
  card_id: '35743b30-0b39-4374-89a5-171e81452e82',
  symbol: 'XAUTUSD',
  side: 'long',
  title: 'Gold, up',
  contracts: 72,
  leverage: 3,
  leverage_chosen_by_code: false,
  margin_mode: 'isolated',
  order_type: 'limit',
  rests: true,
  entry_note: 'Waits for $3,850.00. Nothing fills until the price comes to it.',
  margin_modes: [
    {
      mode: 'isolated',
      title: 'Isolated',
      summary: 'a',
      forced_close_pct: '32.8',
      forced_close_can_cost_paise: 836934,
    },
    {
      mode: 'cross',
      title: 'Cross',
      summary: 'b',
      forced_close_pct: '79.1',
      forced_close_can_cost_paise: 2000000,
    },
  ],
  same_in_both: 'same',
  max_loss_paise: 49800,
  requested_max_loss_paise: 50000,
  nearest_size: false,
  target_gain_paise: 96100,
  funding_per_day_paise: 754,
  margin_paise: 836934,
  entry: '3850',
  entry_paise: 34650000,
  stop: '3800',
  stop_paise: 34200000,
  target: '4024.07',
  target_paise: 36216630,
  liquidation_price: '2602.5',
  safety_line: 'line',
  gap_warning: null,
  why: 'why',
  checks: [],
  allowed: true,
  approvable: false,
  block_reason: null,
  details: [{ key: 'Contracts', value: '72', paise: null }],
  expires_at: '2026-11-12T21:24:51Z',
  expires_in_seconds: 600,
};

const BASE: PreviewDraft = {
  instrument: 'gold',
  side: 'buy',
  maxLossPaise: '50000',
  stop: '3800',
  target: '4024.07',
  leverage: 3,
  orderType: 'market',
};

let sent: Record<string, unknown>[] = [];

function api(body: unknown = CARD): void {
  sent = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, init?: RequestInit) => {
      if (typeof init?.body === 'string')
        sent.push(JSON.parse(init.body) as Record<string, unknown>);
      return new Response(JSON.stringify(body), { status: 200 });
    }),
  );
}

const request = () => new Request('http://localhost/api/v1/cards/preview', { method: 'POST' });

afterEach(() => vi.unstubAllGlobals());

describe('the entry he set reaches the engine', () => {
  it('sends the price for a limit order', async () => {
    api();
    const card = await buildCard(request(), { ...BASE, orderType: 'limit', entry: '3850' });
    expect(isFailure(card)).toBe(false);
    expect(sent).toHaveLength(1);
    expect(sent[0]!.entry).toBe('3850');
  });

  it('sends no entry for a market order, even if one came along', async () => {
    api({ ...CARD, order_type: 'market', rests: false, entry_note: null });
    await buildCard(request(), { ...BASE, entry: '3850' });
    expect(sent[0]).not.toHaveProperty('entry');
  });

  it('refuses a limit order with no price, and calls nothing', async () => {
    api();
    const card = await buildCard(request(), { ...BASE, orderType: 'limit' });
    expect(isFailure(card)).toBe(true);
    if (isFailure(card)) expect(card.failure.status).toBe(422);
    expect(sent).toHaveLength(0);
  });

  it('refuses a stop-limit, which the engine cannot take, rather than placing a limit', async () => {
    api();
    const card = await buildCard(request(), {
      ...BASE,
      orderType: 'stop_limit',
      entry: '3850',
    });
    expect(isFailure(card)).toBe(true);
    expect(sent).toHaveLength(0);
  });

  it('refuses post-only or reduce-only, which the engine cannot take', async () => {
    api();
    for (const flag of ['post_only', 'reduce_only'] as const) {
      const card = await buildCard(request(), { ...BASE, flags: [flag] });
      expect(isFailure(card)).toBe(true);
    }
    expect(sent).toHaveLength(0);
  });
});

describe('the card says what the order will do', () => {
  it('decodes the order type, whether it waits, and the engine’s sentence', () => {
    const card = decodeCard(CARD);
    expect(card).not.toBeNull();
    expect(card!.orderType).toBe('limit');
    expect(card!.rests).toBe(true);
    expect(card!.entryNote).toBe(CARD.entry_note);
  });

  it('fails closed on an order type it does not know', () => {
    expect(decodeCard({ ...CARD, order_type: 'stop' })).toBeNull();
    expect(decodeCard({ ...CARD, rests: 'yes' })).toBeNull();
  });

  it('sums the engine’s three fee rows for the hero, and only when all three are there', () => {
    const fees = [
      { key: 'Entry fee', value: null, paise: 700 },
      { key: 'Exit fee at the stop', value: null, paise: 690 },
      { key: 'GST on fees', value: null, paise: 250 },
    ];
    const withFees = toPreview(
      decodeCard({ ...CARD, details: [...CARD.details, ...fees] })!,
      'gold',
    );
    // Each row as the whole rupees it is shown at (₹7 + ₹7 + ₹3), so the headline adds up.
    expect(withFees.feesWithGstPaise).toBe('1700');
    const short = toPreview(
      decodeCard({ ...CARD, details: [...CARD.details, ...fees.slice(0, 2)] })!,
      'gold',
    );
    expect(short.feesWithGstPaise).toBeUndefined();
  });

  it('carries the engine’s sentence onto the card, and no "live price" fallback', () => {
    const preview = toPreview(decodeCard(CARD)!, 'gold');
    expect(preview.orderType).toBe('limit');
    expect(preview.rests).toBe(true);
    expect(preview.details).toContainEqual({ key: 'Order', value: CARD.entry_note });
    expect(JSON.stringify(preview)).not.toMatch(/not available yet/);
  });
});
