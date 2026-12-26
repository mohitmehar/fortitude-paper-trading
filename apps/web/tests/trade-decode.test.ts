import { describe, expect, it } from 'vitest';

import {
  decodeApproval,
  decodeApprovalWithCode,
  decodeHabitCleared,
  decodeQuietHours,
  decodeRequestDecision,
  decodeResetDone,
  decodeResetPreview,
  decodeRevoked,
} from '../lib/api/decode/actions';
import {
  decodeCandles,
  decodeCard,
  decodeInstruments,
  decodePositions,
  percentOneDecimal,
} from '../lib/api/decode/trade';

/** A card exactly as `POST /v1/cards` sends it (captured from the running api). */
const CARD = {
  card_id: '35743b30-0b39-4374-89a5-171e81452e82',
  symbol: 'XAUTUSD',
  side: 'long',
  title: 'Gold, up',
  contracts: 72,
  leverage: 3,
  leverage_chosen_by_code: false,
  margin_mode: 'isolated',
  order_type: 'market',
  rests: false,
  entry_note: null,
  margin_modes: [
    {
      mode: 'isolated',
      title: 'Isolated',
      summary: 'a',
      forced_close_pct: '32.8333',
      forced_close_can_cost_paise: 836934,
    },
    {
      mode: 'cross',
      title: 'Cross',
      summary: 'b',
      forced_close_pct: '79.1559',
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
  entry: '3874.69',
  entry_paise: 32547396,
  stop: '3800',
  stop_paise: 31920000,
  target: '4024.07',
  target_paise: 33802188,
  liquidation_price: '2602.50011667',
  safety_line: 'line',
  gap_warning: null,
  why: 'why',
  checks: [{ id: 3, name: 'leverage_and_forced_close', passed: true, reason: null, hard: true }],
  allowed: true,
  approvable: false,
  block_reason: null,
  details: [
    { key: 'Contracts', value: '72', paise: null },
    { key: 'Margin held', value: null, paise: 836934 },
  ],
  expires_at: '2026-11-12T21:24:51.549394Z',
  expires_in_seconds: 600,
};

describe('decodeCard fails closed', () => {
  it('reads the card’s prices in rupees, and refuses a card without them', () => {
    const card = decodeCard(CARD);
    expect(card?.entryPaise).toBe('32547396');
    expect(card?.stopPaise).toBe('31920000');
    expect(card?.targetPaise).toBe('33802188');
    expect(decodeCard({ ...CARD, target: null, target_paise: null })?.targetPaise).toBeNull();
    expect(decodeCard({ ...CARD, entry_paise: undefined })).toBeNull();
    expect(decodeCard({ ...CARD, stop_paise: '31920000.5' })).toBeNull();
  });
  it('reads a real card, keeping rupees as integer paise strings', () => {
    const card = decodeCard(CARD);
    expect(card).not.toBeNull();
    expect(card?.maxLossPaise).toBe('49800');
    expect(card?.marginPaise).toBe('836934');
    expect(card?.side).toBe('buy');
    expect(card?.contracts).toBe('72');
    // One decimal, cut down: never further away than it is.
    expect(card?.marginModes[0].forcedClosePct).toBe('32.8');
    expect(card?.marginModes[1].forcedClosePct).toBe('79.1');
    expect(card?.details).toEqual([
      { key: 'Contracts', value: '72' },
      { key: 'Margin held', paise: '836934' },
    ]);
  });

  it.each([
    ['a float rupee figure', { ...CARD, max_loss_paise: 498.5 }],
    ['a rupee figure as text', { ...CARD, max_loss_paise: '498' }],
    ['a price that is not a decimal', { ...CARD, entry: '3,874.69' }],
    ['a negative price', { ...CARD, stop: '-3800' }],
    ['an unknown margin mode', { ...CARD, margin_mode: 'portfolio' }],
    ['one margin option', { ...CARD, margin_modes: [CARD.margin_modes[0]] }],
    ['allowed missing', { ...CARD, allowed: undefined }],
    ['an unknown side', { ...CARD, side: 'up' }],
    ['a detail row with no value and no paise', { ...CARD, details: [{ key: 'x' }] }],
    ['a check with no id', { ...CARD, checks: [{ name: 'x', passed: true, hard: true }] }],
    ['nothing', null],
    ['a string', 'ok'],
  ])('refuses %s', (_name, body) => {
    expect(decodeCard(body)).toBeNull();
  });
});

describe('percentOneDecimal', () => {
  it('cuts, never rounds up', () => {
    expect(percentOneDecimal('99.95')).toBe('99.9');
    expect(percentOneDecimal('0.04')).toBe('0.0');
    expect(percentOneDecimal('12')).toBe('12.0');
  });
  it('refuses nonsense', () => {
    expect(percentOneDecimal('-1')).toBeNull();
    expect(percentOneDecimal('x')).toBeNull();
  });
});

describe('instruments, candles and positions', () => {
  const instrument = {
    symbol: 'XAUTUSD',
    display_name: 'Gold',
    tick_size: '0.01',
    market_open: true,
    shut_note: null,
    mark: '3875.2',
    mark_age_seconds: 3,
  };
  it('reads the rupee mark when the server sends one, and never a float', () => {
    const withRupees = { ...instrument, mark_paise: 32551680 };
    expect(decodeInstruments({ instruments: [withRupees] })?.[0].markPaise).toBe('32551680');
    // An older api sends no rupee mark: no rupees, rather than a guess.
    expect(decodeInstruments({ instruments: [instrument] })?.[0].markPaise).toBeNull();
    expect(
      decodeInstruments({ instruments: [{ ...instrument, mark_paise: null }] })?.[0].markPaise,
    ).toBeNull();
    expect(decodeInstruments({ instruments: [{ ...instrument, mark_paise: 3.5 }] })).toBeNull();
  });
  it('reads an instrument and refuses a malformed mark', () => {
    expect(decodeInstruments({ instruments: [instrument] })?.[0].mark).toBe('3875.2');
    expect(decodeInstruments({ instruments: [{ ...instrument, mark: 'NaN' }] })).toBeNull();
    expect(decodeInstruments({ instruments: [{ ...instrument, market_open: 'yes' }] })).toBeNull();
    expect(decodeInstruments({})).toBeNull();
  });
  it('reads candles to epoch seconds and refuses a bad bar', () => {
    const bar = {
      time: '2026-11-12T00:00:00Z',
      open: '1',
      high: '2',
      low: '0.5',
      close: '1.5',
      volume: '9',
    };
    expect(decodeCandles({ status: 'ok', candles: [bar] })?.[0].time).toBe(1_794_441_600);
    expect(decodeCandles({ status: 'ok', candles: [{ ...bar, high: 'x' }] })).toBeNull();
    expect(decodeCandles({ status: 'mystery', candles: [] })).toBeNull();
  });
  it('sums margin held in integers and refuses a float', () => {
    const position = { margin_paise: 100, realised_paise: 5, unrealised_paise: -20 };
    expect(decodePositions({ positions: [position, position] })).toEqual({
      marginHeldPaise: 200n,
      resultPaise: -30n,
    });
    expect(decodePositions({ positions: [{ ...position, margin_paise: 1.5 }] })).toBeNull();
  });
});

describe('write answers are only success when they are exactly the success shape', () => {
  it('approve and decline name the same request and the right word', () => {
    expect(decodeRequestDecision({ status: 'approved', request_id: 'a' }, 'approved', 'a')).toBe(
      true,
    );
    expect(
      decodeRequestDecision({ status: 'declined', request_id: 'a' }, 'approved', 'a'),
    ).toBeNull();
    expect(
      decodeRequestDecision({ status: 'approved', request_id: 'b' }, 'approved', 'a'),
    ).toBeNull();
    expect(decodeRequestDecision({}, 'approved', 'a')).toBeNull();
  });
  it('an approval says how he gets in, and nothing unknown reads as done', () => {
    const ok = { status: 'approved', request_id: 'a' };
    expect(decodeApproval(ok, 'a')).toBe('email');
    expect(decodeApproval({ ...ok, delivery: 'email' }, 'a')).toBe('email');
    expect(decodeApproval({ ...ok, delivery: 'passcode', account_ready: true }, 'a')).toBe(
      'passcode-ready',
    );
    expect(decodeApproval({ ...ok, delivery: 'passcode', account_ready: false }, 'a')).toBe(
      'passcode-blocked',
    );
    expect(decodeApproval({ ...ok, delivery: 'passcode' }, 'a')).toBeNull();
    // His own code, or null from an api that shares one (ADR 0014).
    const ready = { ...ok, delivery: 'passcode', account_ready: true };
    expect(decodeApprovalWithCode({ ...ready, activation_code: 'KX4T-9QMP' }, 'a')).toEqual({
      delivery: 'passcode-ready',
      code: 'KX4T-9QMP',
    });
    expect(decodeApprovalWithCode(ready, 'a')?.code).toBeNull();
    expect(decodeApproval({ ...ok, delivery: 'pigeon' }, 'a')).toBeNull();
    expect(decodeApproval({ ...ok, request_id: 'b' }, 'a')).toBeNull();
  });
  it('revoke needs the user and a whole count', () => {
    expect(decodeRevoked({ status: 'revoked', user_id: 'u', sessions_ended: 2 }, 'u')).toEqual({
      sessionsEnded: 2,
    });
    expect(decodeRevoked({ status: 'revoked', user_id: 'u', sessions_ended: 1.5 }, 'u')).toBeNull();
    expect(decodeRevoked({ status: 'revoked', user_id: 'x', sessions_ended: 0 }, 'u')).toBeNull();
  });
  it('quiet hours come back as the server stored them', () => {
    expect(decodeQuietHours({ start: '23:00', end: '07:30' })).toEqual({
      from: '23:00',
      to: '07:30',
    });
    expect(decodeQuietHours({ start: '25:00', end: '07:30' })).toBeNull();
    expect(decodeQuietHours({ start: '23:00' })).toBeNull();
  });
  it('a reset preview is not a reset, and a reset needs its own shape', () => {
    const preview = {
      needs_confirm: true,
      needs_position_confirm: false,
      message: 'm',
      new_paise: 2_500_000,
      open_positions: [],
      result_paise: 0,
    };
    expect(decodeResetPreview(preview)?.newPaise).toBe('2500000');
    expect(decodeResetDone(preview)).toBeNull();
    const done = {
      needs_confirm: false,
      starting_paise: 2_500_000,
      reset_count: 1,
      positions_closed: 0,
      result_paise: 0,
      default_risk_paise: 50_000,
    };
    expect(decodeResetDone(done)).toEqual({
      startingPaise: '2500000',
      resetCount: 1,
      positionsClosed: 0,
    });
    expect(decodeResetPreview(done)).toBeNull();
    expect(decodeResetDone({ ...done, reset_count: 0 })).toBeNull();
  });
  it('a habit clear needs the server’s own sentence', () => {
    expect(decodeHabitCleared({ cleared: {}, total: 0, message: 'There was nothing.' })).toEqual({
      total: 0,
      message: 'There was nothing.',
    });
    expect(decodeHabitCleared({ total: 0, message: '' })).toBeNull();
    expect(decodeHabitCleared({ message: 'x' })).toBeNull();
  });
});
