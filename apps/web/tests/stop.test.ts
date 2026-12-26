import { describe, expect, it } from 'vitest';

import {
  decodeCloseAllDone,
  decodeClosePreview,
  decodeResumed,
  decodeStopReceipt,
  decodeStopState,
} from '../lib/api/decode/stop';

/**
 * S26. These decoders carry one unusual weight: the screen above them tells a
 * frightened person whether his trading is halted. A reply this layer cannot
 * fully read must decode to `null` so the screen says it cannot tell - never to
 * a partly-filled object that renders as "everything is paused".
 */

const RECEIPT = {
  engaged_at: '2026-11-24T09:30:00Z',
  halted: [
    { kind: 'strategy_run', owner_id: 'run-1', was: 'running' },
    { kind: 'agent', owner_id: 'agent-1', was: 'live_auto' },
  ],
  cancelled_entries: ['FT-1124-0001-E'],
  cancelled_cards: ['card-1'],
  kept_stops: ['FT-1124-0002-S', 'FT-1124-0002-T'],
  positions_kept: 2,
  elapsed_ms: 180,
  repeat: false,
  message: 'Everything is paused. Your stops are still in place.',
  kept_message: '2 open trades keep their stops.',
};

describe('decodeStopReceipt', () => {
  it('reads the receipt, the halted owners and what each one was', () => {
    const r = decodeStopReceipt(RECEIPT);
    expect(r).not.toBeNull();
    expect(r?.positionsKept).toBe(2);
    expect(r?.keptStops).toHaveLength(2);
    // The previous status is kept because the resume button restores exactly it.
    expect(r?.halted.map((o) => o.was)).toEqual(['running', 'live_auto']);
  });

  it('refuses a receipt that claims open trades but says nothing about their stops', () => {
    // The reassurance IS the content of this screen. Without it there is
    // nothing worth rendering, and a silent omission would read as "no stops".
    expect(decodeStopReceipt({ ...RECEIPT, kept_message: null })).toBeNull();
  });

  it('accepts no kept sentence when nothing is open', () => {
    const r = decodeStopReceipt({
      ...RECEIPT,
      positions_kept: 0,
      kept_stops: [],
      kept_message: null,
    });
    expect(r?.positionsKept).toBe(0);
    expect(r?.keptMessage).toBeNull();
  });

  it('refuses a missing message, a bad count, or an owner with no previous status', () => {
    expect(decodeStopReceipt({ ...RECEIPT, message: '' })).toBeNull();
    expect(decodeStopReceipt({ ...RECEIPT, positions_kept: -1 })).toBeNull();
    expect(decodeStopReceipt({ ...RECEIPT, positions_kept: 1.5 })).toBeNull();
    expect(
      decodeStopReceipt({ ...RECEIPT, halted: [{ kind: 'agent', owner_id: 'a' }] }),
    ).toBeNull();
    expect(
      decodeStopReceipt({ ...RECEIPT, halted: [{ kind: 'nonsense', owner_id: 'a', was: 'x' }] }),
    ).toBeNull();
    expect(decodeStopReceipt({ ...RECEIPT, repeat: 'yes' })).toBeNull();
    expect(decodeStopReceipt(null)).toBeNull();
    expect(decodeStopReceipt([RECEIPT])).toBeNull();
  });
});

describe('decodeStopState', () => {
  it('reads a halt with its live receipt, so a reload still shows it', () => {
    const s = decodeStopState({
      stopped: true,
      by_platform: false,
      message: 'Everything is paused.',
      receipt: RECEIPT,
    });
    expect(s?.stopped).toBe(true);
    expect(s?.receipt?.halted).toHaveLength(2);
  });

  it('reads a platform halt, which offers him nothing to turn back on', () => {
    const s = decodeStopState({
      stopped: true,
      by_platform: true,
      message: 'Trading is paused by Fortitude.',
      receipt: null,
    });
    expect(s?.byPlatform).toBe(true);
    expect(s?.receipt).toBeNull();
  });

  it('reads the ordinary case: not stopped, nothing to show', () => {
    const s = decodeStopState({
      stopped: false,
      by_platform: false,
      message: null,
      receipt: null,
    });
    expect(s).toEqual({ stopped: false, byPlatform: false, message: null, receipt: null });
  });

  it('refuses a reply that contradicts itself', () => {
    // Not stopped and yet carrying a live receipt: one of the two is wrong and
    // this screen is not the place to guess which.
    expect(
      decodeStopState({ stopped: false, by_platform: false, message: null, receipt: RECEIPT }),
    ).toBeNull();
    expect(
      decodeStopState({ stopped: 'yes', by_platform: false, message: null, receipt: null }),
    ).toBeNull();
    expect(decodeStopState({ stopped: true, message: null, receipt: null })).toBeNull();
  });
});

describe('decodeResumed', () => {
  it('reads a resumed owner and how many are still paused', () => {
    const r = decodeResumed({
      resumed: 'strategy_run',
      owner_id: 'run-1',
      still_halted: 1,
      message: 'Back on.',
    });
    expect(r).toEqual({
      resumed: 'strategy_run',
      ownerId: 'run-1',
      stillHalted: 1,
      message: 'Back on.',
    });
  });

  it('reads his own pause being lifted, which names no owner', () => {
    const r = decodeResumed({
      resumed: 'user',
      owner_id: null,
      still_halted: 2,
      message: 'You can place trades again.',
    });
    expect(r?.ownerId).toBeNull();
    expect(r?.stillHalted).toBe(2);
  });

  it('refuses an unknown kind or a missing sentence', () => {
    expect(
      decodeResumed({ resumed: 'everything', owner_id: null, still_halted: 0, message: 'x' }),
    ).toBeNull();
    expect(
      decodeResumed({ resumed: 'user', owner_id: null, still_halted: 0, message: '' }),
    ).toBeNull();
  });
});

const PREVIEW = {
  token: 'tok-1',
  issued_at: '2026-11-24T09:30:00Z',
  expires_at: '2026-11-24T09:31:00Z',
  result_paise: -250000,
  per_position: [
    { key: 'Gold', value: null, paise: -150000 },
    { key: 'Silver', value: null, paise: -100000 },
  ],
  blocked: null,
  message: 'Closing everything now would give you -₹2,500.',
};

describe('decodeClosePreview', () => {
  it('reads the token, the total and the per-trade rows', () => {
    const p = decodeClosePreview(PREVIEW);
    expect(p?.token).toBe('tok-1');
    expect(p?.resultPaise).toBe(-250000);
    expect(p?.perPosition).toEqual([
      { name: 'Gold', paise: -150000 },
      { name: 'Silver', paise: -100000 },
    ]);
  });

  it('reads a blocked preview, which offers nothing to confirm', () => {
    const p = decodeClosePreview({
      ...PREVIEW,
      token: null,
      per_position: [],
      result_paise: 0,
      blocked: 'stale_price',
      message: 'Prices are too old to close at right now.',
    });
    expect(p?.token).toBeNull();
    expect(p?.blocked).toBe('stale_price');
  });

  it('refuses a blocked preview that still hands back a token', () => {
    // Blocked and confirmable at once. Acting on that could close positions at
    // a price the server already said it would not stand behind.
    expect(decodeClosePreview({ ...PREVIEW, blocked: 'stale_price' })).toBeNull();
  });

  it('refuses an unknown block reason or an unreadable row', () => {
    expect(decodeClosePreview({ ...PREVIEW, token: null, blocked: 'who_knows' })).toBeNull();
    expect(
      decodeClosePreview({ ...PREVIEW, per_position: [{ key: 'Gold', paise: null }] }),
    ).toBeNull();
    expect(decodeClosePreview({ ...PREVIEW, result_paise: '250000' })).toBeNull();
  });
});

describe('decodeCloseAllDone', () => {
  it('reads what was closed and for how much', () => {
    expect(
      decodeCloseAllDone({
        positions_closed: 2,
        result_paise: -250000,
        message: 'Closed 2 trades.',
      }),
    ).toEqual({ positionsClosed: 2, resultPaise: -250000, message: 'Closed 2 trades.' });
  });

  it('reads a zero result, which is a real outcome and not a missing one', () => {
    const d = decodeCloseAllDone({
      positions_closed: 1,
      result_paise: 0,
      message: 'Closed 1 trade.',
    });
    expect(d?.resultPaise).toBe(0);
  });

  it('refuses a missing figure or sentence', () => {
    expect(decodeCloseAllDone({ positions_closed: 1, message: 'x' })).toBeNull();
    expect(decodeCloseAllDone({ positions_closed: -1, result_paise: 0, message: 'x' })).toBeNull();
    expect(decodeCloseAllDone({ positions_closed: 1, result_paise: 0, message: '' })).toBeNull();
  });
});
