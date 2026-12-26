import { afterEach, describe, expect, it, vi } from 'vitest';

import { placeOrder } from '../lib/api/actions';
import { decodePlaced, decodePositionList } from '../lib/api/decode/trade';

const CARD = '11111111-1111-4111-8111-111111111111';

const placed = {
  card_id: CARD,
  margin_mode: 'isolated',
  placed: true,
  message: 'Placed.',
  reason_code: null,
  block_reason: null,
  entry_order_id: 'FT-1',
  stop_order_id: 'FT-2',
  target_order_id: null,
  protected: true,
  filled_contracts: 3,
  average_entry: '4012.5',
  checks: [],
};

function answer(status: number, body: unknown): void {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response(JSON.stringify(body), { status })),
  );
}

afterEach(() => vi.unstubAllGlobals());

describe('placing an order shows only what the server confirmed', () => {
  it('decodes a placement into exactly the server fields', () => {
    const view = decodePlaced(placed);
    expect(view).toMatchObject({
      placed: true,
      filledContracts: 3,
      averageEntry: '4012.5',
      protected: true,
    });
  });

  it('is not a placement without an entry order id, whatever `placed` says', () => {
    expect(decodePlaced({ ...placed, entry_order_id: null })).toBeNull();
  });

  it('fails closed on a shape it does not know', () => {
    expect(decodePlaced({ ...placed, filled_contracts: '3' })).toBeNull();
    expect(decodePlaced({ ...placed, average_entry: 4012.5 })).toBeNull();
    expect(decodePlaced('placed')).toBeNull();
  });

  it('returns the placement on a confirmed fill', async () => {
    answer(200, placed);
    const result = await placeOrder(CARD);
    expect(result.ok).toBe(true);
    if (result.ok) expect(result.value.filledContracts).toBe(3);
  });

  it('shows the engine’s block sentence when it answers 200 but not placed', async () => {
    answer(200, {
      ...placed,
      placed: false,
      entry_order_id: null,
      filled_contracts: 0,
      average_entry: null,
      protected: false,
      message: 'Not placed.',
      block_reason: 'You already have the most open trades allowed.',
    });
    const result = await placeOrder(CARD);
    expect(result).toEqual({
      ok: false,
      message: 'You already have the most open trades allowed.',
    });
  });

  it('shows the api’s own sentence on a refusal', async () => {
    answer(409, { detail: 'This card has expired. Build a new one.' });
    const result = await placeOrder(CARD);
    expect(result).toEqual({ ok: false, message: 'This card has expired. Build a new one.' });
  });

  it('says it cannot tell when a 200 is unreadable, and shows no success', async () => {
    answer(200, { ok: true });
    const result = await placeOrder(CARD);
    expect(result.ok).toBe(false);
  });

  it('says nothing was placed when the network fails', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new Error('offline');
      }),
    );
    const result = await placeOrder(CARD);
    expect(result.ok).toBe(false);
  });
});

describe('positions are read back, not assumed', () => {
  const row = {
    symbol: 'XAUTUSD',
    display_name: 'Gold',
    side: 'long',
    contracts: 3,
    average_entry: '4012.5',
    mark: '4013.0',
    mark_age_seconds: 2,
    unrealised_paise: -120,
    realised_paise: 0,
    leverage: 3,
    margin_paise: 150000,
    liquidation_price: '3300.1',
    margin_mode: 'isolated',
    stop_price: '3990.0',
    target_price: null,
    protected: true,
    opened_at: '2026-11-14T08:00:00Z',
  };

  it('keeps rupee figures as integer-paise strings', () => {
    const rows = decodePositionList({ positions: [row] });
    expect(rows?.[0]?.unrealisedPaise).toBe('-120');
    expect(rows?.[0]?.marginPaise).toBe('150000');
  });

  it('refuses a row with a float in a rupee field', () => {
    expect(decodePositionList({ positions: [{ ...row, unrealised_paise: -1.5 }] })).toBeNull();
  });
});
