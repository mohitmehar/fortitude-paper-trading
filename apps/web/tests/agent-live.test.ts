import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  placeAgentProposal,
  previewMandate,
  signMandate,
  switchOnStrategy,
} from '../lib/api/actions';
import { fetchSwitchOnPreviewAt, switchOnPath } from '../lib/api/browser';
import { decodeEventCard, decodeMandate } from '../lib/api/decode/agent';

/**
 * Track E: the agent's mandate, its event card and a strategy's switch-on now
 * talk to the real api. Written before the code, because each of these is a
 * signature (rule 3: the AI proposes, the trader signs) and the money path
 * says tests first.
 *
 * Three things are pinned here:
 *
 * 1. **The bodies are the api's**: snake_case, whole rupees as integers, and
 *    `confirm: true` only on the slide. `SwitchOnBody` and `MandateBody` are
 *    `extra="forbid"`, so a camelCase field is a 422 the screen used to swallow.
 * 2. **The agent's approval is confirm-each, always** (Q18, D8). The body sends
 *    it explicitly and nothing on the agent's path can send another value.
 * 3. **Success is only what the server confirmed.** A refusal is the server's
 *    own sentence, and a 2xx the screen cannot read is not a success.
 */

type Call = { url: string; init: RequestInit };

function answer(status: number, body: unknown): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init: RequestInit) => {
      calls.push({ url, init });
      return new Response(JSON.stringify(body), { status });
    }),
  );
  return calls;
}

function sent(call: Call | undefined): Record<string, unknown> {
  return JSON.parse(String(call?.init.body)) as Record<string, unknown>;
}

afterEach(() => vi.unstubAllGlobals());

// --- the mandate (S22) ----------------------------------------------------------

const MANDATE = {
  event_types: [
    {
      kind: 'CPI',
      name: 'US inflation figures',
      description: 'How fast prices rose in the US last month.',
      default_instruments: ['Gold', 'Silver'],
    },
    {
      kind: 'EIA',
      name: 'US oil stockpiles',
      description: 'How much crude oil the US has in store.',
      default_instruments: ['Oil'],
    },
  ],
  instruments: [
    { id: 'XAUTUSD', name: 'Gold' },
    { id: 'OILUSD', name: 'Oil' },
  ],
  budget_paise: 1_000_000,
  max_budget_paise: 2_500_000,
  per_trade_paise: 20_000,
  daily_loss_paise: 50_000,
  total_loss_paise: 125_000,
  max_leverage: 3,
  open_positions: 2,
  trades_per_day: 3,
  expiry_days: 14,
  approval: 'confirm_each',
  approval_note: 'Every trade the agent suggests waits for you to confirm it, for the whole beta.',
  cannot_do: ['It cannot place an order.'],
  current: {
    status: 'active',
    version: 2,
    signed_at: '2026-11-12T13:10:00+00:00',
    expires_at: '2026-11-26T13:10:00+00:00',
    event_types: ['CPI'],
    instruments: ['XAUTUSD'],
    budget_paise: 500_000,
  },
  next_event_note: 'Next: US inflation figures, Wed 18 Nov, 7:00 pm IST.',
};

describe('the mandate, read from GET /v1/agent/mandate', () => {
  it('keeps every figure as integer paise in a string, from the server', () => {
    const m = decodeMandate(MANDATE);
    expect(m.budgetPaise).toBe('1000000');
    expect(m.maxBudgetPaise).toBe('2500000');
    expect(m.perTradePaise).toBe('20000');
    expect(m.dailyLossPaise).toBe('50000');
    expect(m.totalLossPaise).toBe('125000');
    expect(m.eventTypes.map((t) => t.kind)).toEqual(['CPI', 'EIA']);
    expect(m.instruments[0]).toEqual({ id: 'XAUTUSD', name: 'Gold' });
  });

  it('carries no approval field: there is no choice to render (Q18)', () => {
    const m = decodeMandate(MANDATE);
    expect(Object.keys(m)).not.toContain('approval');
  });

  it('reads the mandate he already signed, with its version and end', () => {
    const m = decodeMandate(MANDATE);
    expect(m.current).toMatchObject({
      status: 'active',
      version: 2,
      eventTypes: ['CPI'],
      instruments: ['XAUTUSD'],
      budgetPaise: '500000',
    });
    expect(m.current?.expiresAt).toBe('2026-11-26T13:10:00+00:00');
    expect(decodeMandate({ ...MANDATE, current: null }).current).toBeNull();
  });

  it('reads the limits he signed, not the defaults, and leaves out any it was not sent', () => {
    const signed = decodeMandate({
      ...MANDATE,
      current: {
        ...MANDATE.current,
        per_trade_paise: 7_500,
        daily_loss_paise: 20_000,
        total_loss_paise: 75_000,
        max_leverage: 5,
        open_positions: 3,
        trades_per_day: 5,
      },
    }).current;
    expect(signed).toMatchObject({
      perTradePaise: '7500',
      dailyLossPaise: '20000',
      totalLossPaise: '75000',
      maxLeverage: 5,
      openPositions: 3,
      tradesPerDay: 5,
    });
    const older = decodeMandate(MANDATE).current;
    expect(older?.perTradePaise).toBeNull();
    expect(older?.maxLeverage).toBeNull();
  });

  it('refuses a body it does not know rather than drawing a half mandate', () => {
    expect(() => decodeMandate({ ...MANDATE, budget_paise: '10000.5' })).toThrow();
    expect(() => decodeMandate({ ...MANDATE, event_types: 'CPI' })).toThrow();
  });
});

describe('signing the mandate: POST /v1/agent/mandate', () => {
  const choice = {
    eventTypes: ['CPI', 'EIA'],
    instruments: ['XAUTUSD', 'OILUSD'],
    budgetRupees: '10000',
    perTradeRupees: '200',
    dailyLossRupees: '',
  };

  it('previews with confirm false, in the api’s own field names', async () => {
    const calls = answer(200, {
      budget_paise: 1_000_000,
      per_trade_paise: 20_000,
      daily_loss_paise: 50_000,
      total_loss_paise: 125_000,
      worst_day_paise: 50_000,
      approval: 'confirm_each',
      expiry_days: 14,
      allowed: true,
    });
    const result = await previewMandate(choice);
    expect(calls[0]?.url).toBe('/api/v1/agent/mandate');
    expect(sent(calls[0])).toEqual({
      event_types: ['CPI', 'EIA'],
      instruments: ['XAUTUSD', 'OILUSD'],
      budget_rupees: 10000,
      per_trade_rupees: 200,
      daily_loss_rupees: null,
      approval: 'confirm_each',
      confirm: false,
    });
    expect(result.ok).toBe(true);
    if (result.ok) {
      expect(result.value.worstDayPaise).toBe('50000');
      expect(result.value.allowed).toBe(true);
    }
  });

  it('signs with confirm true and returns only what the server confirmed', async () => {
    const calls = answer(200, {
      budget_paise: 1_000_000,
      per_trade_paise: 20_000,
      daily_loss_paise: 50_000,
      total_loss_paise: 125_000,
      worst_day_paise: 50_000,
      approval: 'confirm_each',
      expiry_days: 14,
      allowed: true,
      agent_id: '22222222-2222-4222-8222-222222222222',
      version: 3,
      message: 'Signed. The agent runs for 14 days.',
    });
    const result = await signMandate(choice);
    expect(sent(calls[0]).confirm).toBe(true);
    expect(sent(calls[0]).approval).toBe('confirm_each');
    expect(result).toEqual({
      ok: true,
      value: { version: 3, message: 'Signed. The agent runs for 14 days.' },
    });
  });

  it('is not signed when the answer has no version, whatever else it says', async () => {
    answer(200, { allowed: true, message: 'Signed.' });
    const result = await signMandate(choice);
    expect(result.ok).toBe(false);
  });

  it('shows the server’s sentence when it refuses', async () => {
    answer(409, {
      error: { code: 'sign_refused', message: 'The budget is more than your free balance.' },
    });
    const result = await signMandate(choice);
    expect(result).toEqual({ ok: false, message: 'The budget is more than your free balance.' });
  });
});

// --- the event card (S23) -------------------------------------------------------

const EVENT = {
  id: '33333333-3333-4333-8333-333333333333',
  name: 'US inflation figures (CPI)',
  kind: 'CPI',
  at_ist: 'Wed 18 Nov, 7:00 pm IST',
  countdown: 'In 2 h 10 min',
  slot: 'event_2h',
  instruments: ['XAUTUSD', 'SLVONUSD'],
  outcomes: [
    {
      id: 'o1',
      text: 'Hotter: prices rose faster than forecast.',
      typical_impact: [{ text: 'Gold, typically: ' }, { paise: -32_000 }],
      worst_impact: [{ text: 'Gold, at worst: ' }, { paise: -61_000 }],
    },
  ],
  past_moves: 'Gold, last 8 events: typically up 0.6%.',
  past_moves_too_few: false,
  his_event_trades: null,
  wallets: [{ text: '7 transfers over US$5m in 24 hours.' }],
  ai_filled: ['thesis', 'case_for', 'case_against', 'invalidation'],
  proposal: {
    card_id: '44444444-4444-4444-8444-444444444444',
    kind: 'trade',
    instrument: 'SLVONUSD',
    side: 'sell',
    thesis: 'A hotter figure has pushed silver down after most recent releases.',
    for_it: 'Silver fell after 2 of the last 3 hotter releases.',
    against_it: 'One of those reversed within the hour.',
    invalidation: 'Silver back above $31.20 by 8 pm.',
    invalidation_kind: 'price_cross',
    status: 'proposed',
    max_loss_paise: 22_000,
    max_gain_paise: 38_800,
    cost_to_hold_paise_per_day: 1_200,
    reduce_only: false,
    expires_in_seconds: 600,
  },
};

describe('the event card, read from GET /v1/agent/events/{id}', () => {
  it('turns every rupee impact into integer paise for <MoneyText/>', () => {
    const card = decodeEventCard(EVENT);
    expect(card.outcomes[0]?.typicalImpact).toEqual([
      { text: 'Gold, typically: ' },
      { paise: '-32000' },
    ]);
    expect(card.outcomes[0]?.worstImpact[1]).toEqual({ paise: '-61000' });
  });

  it('names the markets in words, never by a ticker', () => {
    const card = decodeEventCard(EVENT);
    expect(card.instrument).toBe('Gold, Silver');
    expect(card.cardTitle).toBe('Sell Silver');
  });

  it('keeps the money on the card code built, not on the proposal (A3)', () => {
    const card = decodeEventCard(EVENT);
    const keys = Object.keys(card.proposal ?? {});
    expect(keys.some((k) => /paise|size|leverage|contracts/i.test(k))).toBe(false);
    expect(card.proposal?.cardId).toBe('44444444-4444-4444-8444-444444444444');
    expect(card.maxLossPaise).toBe('22000');
    expect(card.maxGainPaise).toBe('38800');
    expect(card.costToHoldPaisePerDay).toBe('1200');
  });

  it('shows a wallet figure with its source and time only when the server sent them', () => {
    const card = decodeEventCard(EVENT);
    expect(card.wallets).toEqual([{ text: '7 transfers over US$5m in 24 hours.' }]);
    const withSource = decodeEventCard({
      ...EVENT,
      wallets: [{ text: 'x', source: 'Public chain records', at: '4:52 pm' }],
    });
    expect(withSource.wallets[0]).toEqual({
      text: 'x',
      source: 'Public chain records',
      at: '4:52 pm',
    });
  });

  it('says "Nothing to do" as a real answer', () => {
    const card = decodeEventCard({ ...EVENT, proposal: null, nothing_note: 'Nothing to do.' });
    expect(card.proposal).toBeNull();
    expect(card.nothingNote).toBe('Nothing to do.');
    expect(card.maxLossPaise).toBeUndefined();
  });
});

describe('the proposal goes through the normal order path', () => {
  it('places the card the agent proposed by its id, and nothing else', async () => {
    const calls = answer(409, {
      error: {
        code: 'CARD_NOT_APPROVABLE',
        message: 'This card cannot be placed. Build a new one.',
      },
    });
    const result = await placeAgentProposal('44444444-4444-4444-8444-444444444444');
    expect(calls[0]?.url).toBe('/api/v1/orders');
    expect(sent(calls[0])).toEqual({ card_id: '44444444-4444-4444-8444-444444444444' });
    expect(result).toEqual({
      ok: false,
      message: 'This card cannot be placed. Build a new one.',
    });
  });
});

// --- switching a strategy on (S19) ---------------------------------------------

const PREVIEW = {
  slug: 'gold-trend',
  instrument: 'Gold',
  version: 1,
  budget_paise: 1_000_000,
  per_trade_paise: 20_000,
  per_trade_cap_paise: 20_000,
  daily_loss_paise: 50_000,
  daily_loss_cap_paise: 50_000,
  total_loss_paise: 125_000,
  worst_day_paise: 50_000,
  approval: 'confirm_each',
  expiry_days: 30,
  allowed: true,
  automatic_unlocked: false,
  automatic_note: 'Automatic unlocks after 5 confirmed trades.',
};

describe('re-pricing the switch-on form sends what the api accepts', () => {
  it('sends whole rupees as integers in snake_case, and an empty box as null', async () => {
    const calls = answer(200, PREVIEW);
    await fetchSwitchOnPreviewAt(switchOnPath('gold-trend'), {
      budgetRupees: '10000',
      perTradeRupees: '',
      dailyLossRupees: '500',
      approval: 'confirm_each',
    });
    expect(calls[0]?.url).toBe('/api/v1/strategies/gold-trend/switch-on');
    expect(sent(calls[0])).toEqual({
      budget_rupees: 10000,
      per_trade_rupees: null,
      daily_loss_rupees: 500,
      approval: 'confirm_each',
    });
  });

  it('sends an empty budget as zero, so the server says it is too low', async () => {
    const calls = answer(200, PREVIEW);
    await fetchSwitchOnPreviewAt(switchOnPath('gold-trend'), { budgetRupees: '' });
    expect(sent(calls[0]).budget_rupees).toBe(0);
  });
});

describe('the switch-on slide: POST with confirm', () => {
  const input = {
    budgetRupees: '10000',
    perTradeRupees: '200',
    dailyLossRupees: '500',
    approval: 'confirm_each' as const,
    version: 1,
  };

  it('signs with confirm true and the version he read', async () => {
    const calls = answer(200, {
      ...PREVIEW,
      run_id: '55555555-5555-4555-8555-555555555555',
      message: 'Switched on. Each trade it suggests waits for you to confirm.',
    });
    const result = await switchOnStrategy(switchOnPath('gold-trend'), input);
    expect(sent(calls[0])).toEqual({
      budget_rupees: 10000,
      per_trade_rupees: 200,
      daily_loss_rupees: 500,
      approval: 'confirm_each',
      version: 1,
      confirm: true,
    });
    expect(result).toEqual({
      ok: true,
      value: {
        runId: '55555555-5555-4555-8555-555555555555',
        message: 'Switched on. Each trade it suggests waits for you to confirm.',
      },
    });
  });

  it('is not switched on without a run id, whatever the message says', async () => {
    answer(200, { ...PREVIEW, message: 'Switched on.' });
    const result = await switchOnStrategy(switchOnPath('gold-trend'), input);
    expect(result.ok).toBe(false);
  });

  it('shows one owner per market as the server’s own sentence', async () => {
    answer(409, {
      error: {
        code: 'switch_on_refused',
        message: 'You already have a strategy running on Gold.',
      },
    });
    const result = await switchOnStrategy(switchOnPath('gold-trend'), input);
    expect(result).toEqual({
      ok: false,
      message: 'You already have a strategy running on Gold.',
    });
  });
});
