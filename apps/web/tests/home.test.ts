import { describe, expect, it } from 'vitest';

import { greetingFor } from '../lib/greeting';
import { DECIDE_INFO } from '../components/onboarding/decide-info';
import { inviteToken } from '../components/onboarding/invite-token';
import {
  decodeAccount,
  decodeAgentState,
  decodeStopRisk,
  decodeSummary,
  istWhen,
  marketNames,
  nearStop,
  readHomeAlerts,
  upcomingEvents,
} from '../lib/api/decode/home';
import { DECIDE_LABELS } from '../lib/api/onboarding';
import type { AlertRow } from '../lib/wire/trust';

/** Home (S11) and the onboarding pieces it shares: real data or nothing. */

const ACCOUNT = {
  starting_paise: 2_500_000,
  balance_paise: 2_480_000,
  unrealised_paise: 12_000,
  equity_paise: 2_492_000,
  locked_margin_paise: 400_000,
  free_paise: 2_092_000,
  open_positions: 2,
};

describe('the money card reads /v1/account as the wallet states it', () => {
  it('keeps every figure as integer paise', () => {
    expect(decodeAccount(ACCOUNT)).toEqual({
      startingPaise: 2_500_000,
      equityPaise: 2_492_000,
      lockedPaise: 400_000,
      freePaise: 2_092_000,
      unrealisedPaise: 12_000,
      openPositions: 2,
    });
  });

  it('refuses a float or a missing figure rather than guessing', () => {
    expect(decodeAccount({ ...ACCOUNT, equity_paise: 24920.5 })).toBeNull();
    expect(decodeAccount({ ...ACCOUNT, free_paise: undefined })).toBeNull();
    expect(decodeAccount(null)).toBeNull();
  });
});

function alert(over: Partial<AlertRow>): AlertRow {
  return {
    id: 'a',
    kind: 'order_filled',
    severity: 'normal',
    title: 'Filled',
    body: 'Your gold trade filled.',
    at: '10:00 am',
    read: false,
    held: false,
    ...over,
  };
}

describe('the one thing that needs him, and the latest summary', () => {
  it('picks the newest unread approval, and the newest summary day from its link', () => {
    const rows = [
      alert({ id: '1', kind: 'order_filled' }),
      alert({ id: '2', kind: 'card_needs_approval', read: true }),
      alert({ id: '3', kind: 'card_needs_approval', title: 'A card waits', href: '/trade/card' }),
      alert({ id: '4', kind: 'daily_summary', href: '/summary/2026-11-16' }),
      alert({ id: '5', kind: 'daily_summary', href: '/summary/2026-11-15' }),
    ];
    const read = readHomeAlerts(rows);
    expect(read.needsYou?.id).toBe('3');
    expect(read.summaryDay).toBe('2026-11-16');
  });

  it('finds nothing when nothing waits, and ignores a summary link it cannot read', () => {
    const read = readHomeAlerts([
      alert({ kind: 'daily_summary', href: '/somewhere-else' }),
      alert({ kind: 'card_needs_approval', read: true }),
    ]);
    expect(read).toEqual({ needsYou: null, summaryDay: null });
  });
});

describe('the daily summary decodes what fortitude_api.summary stored', () => {
  const BODY = {
    trading_day: '2026-11-16',
    closed_count: 2,
    net_paise: 17_200,
    net: '₹172.00',
    trades: [
      { order_id: 'FT-1', instrument: 'Silver', direction: 'long', net_paise: 35_200 },
      { order_id: 'FT-2', instrument: 'Oil', direction: 'sell', net_paise: -18_000 },
    ],
    open: [
      { instrument: 'Gold', side: 'long', contracts: 3, protected: true, unrealised_paise: 0 },
    ],
    open_count: 1,
    unprotected_count: 0,
    stopouts: 1,
    alerts: 2,
  };

  it('keeps the api’s own figures', () => {
    const s = decodeSummary(BODY);
    expect(s?.netPaise).toBe(17_200);
    expect(s?.trades.map((t) => t.netPaise)).toEqual([35_200, -18_000]);
    expect(s?.open).toEqual([{ instrument: 'Gold', side: 'long', protected: true }]);
    expect(s?.stopouts).toBe(1);
  });

  it('refuses a trade with no figure', () => {
    expect(
      decodeSummary({
        ...BODY,
        trades: [{ order_id: 'FT-1', instrument: 'Silver', direction: 'long' }],
      }),
    ).toBeNull();
  });
});

describe('the agent teaser', () => {
  it('says no mandate when none is current, and reads the status when one is', () => {
    expect(decodeAgentState({ current: null })).toEqual({ status: null, instruments: [] });
    expect(decodeAgentState({ current: { status: 'signed', instruments: ['OILUSD'] } })).toEqual({
      status: 'signed',
      instruments: ['OILUSD'],
    });
    expect(decodeAgentState('nope')).toBeNull();
  });
});

describe('the greeting', () => {
  it('follows the hour in India', () => {
    expect(greetingFor(6)).toBe('Good morning');
    expect(greetingFor(13)).toBe('Good afternoon');
    expect(greetingFor(19)).toBe('Good evening');
    expect(greetingFor(4)).toBe('Good morning');
    expect(greetingFor(2)).toBe('Hello');
    expect(greetingFor(22)).toBe('Hello');
  });
});

describe('an invite pasted into onboarding', () => {
  const TOKEN = `${'0'.repeat(8)}-0000-0000-0000-${'0'.repeat(12)}.${'a'.repeat(12)}`;

  it('takes the whole emailed link or the token on its own', () => {
    expect(inviteToken(`https://fortitude.example/invite/${TOKEN}`)).toBe(TOKEN);
    expect(inviteToken(`  ${TOKEN}  `)).toBe(TOKEN);
  });

  it('refuses anything that is not an invite', () => {
    expect(inviteToken('KISA-7Q4M')).toBeNull();
    expect(inviteToken('https://fortitude.example/home')).toBeNull();
  });
});

describe('every answer to "How do you decide?" says what home will lead with', () => {
  it('has a line, a reply and a home promise for each of the api’s five codes', () => {
    for (const code of Object.keys(DECIDE_LABELS)) {
      expect(DECIDE_INFO[code]?.home).toBeTruthy();
      expect(DECIDE_INFO[code]?.reply).toBeTruthy();
    }
    // Links are not built yet, and the card says so.
    expect(DECIDE_INFO.link.soon).toBe(true);
  });
});

describe('the money card reads every stop from /v1/positions, as the engine counts it', () => {
  const BODY = {
    at_risk_if_all_stops_hit_paise: 112_000,
    positions: [
      { symbol: 'XAUTUSD', loss_at_stop_paise: 50_000, distance_to_stop_paise: 31_000 },
      { symbol: 'OILUSD', loss_at_stop_paise: 50_000, distance_to_stop_paise: 4_000 },
      { symbol: 'SLVONUSD', loss_at_stop_paise: 12_000, distance_to_stop_paise: null },
    ],
  };

  it('keeps the server’s total and each position’s own figures, in paise', () => {
    const r = decodeStopRisk(BODY);
    expect(r?.atRiskPaise).toBe(112_000);
    expect(r?.bySymbol.XAUTUSD).toEqual({ lossAtStopPaise: 50_000, distanceToStopPaise: 31_000 });
    expect(r?.bySymbol.SLVONUSD).toEqual({ lossAtStopPaise: 12_000, distanceToStopPaise: null });
  });

  it('draws no total when the server could not count one, and adds nothing up itself', () => {
    const r = decodeStopRisk({ ...BODY, at_risk_if_all_stops_hit_paise: null });
    expect(r?.atRiskPaise).toBeNull();
    expect(r?.bySymbol.OILUSD.lossAtStopPaise).toBe(50_000);
  });

  it('refuses a float or a missing list rather than guessing', () => {
    expect(decodeStopRisk({ ...BODY, at_risk_if_all_stops_hit_paise: 1120.5 })).toBeNull();
    expect(decodeStopRisk({ at_risk_if_all_stops_hit_paise: 0 })).toBeNull();
    expect(
      decodeStopRisk({ ...BODY, positions: [{ symbol: 'X', loss_at_stop_paise: 1.5 }] }),
    ).toBeNull();
  });

  it('says a trade is close to its stop within a quarter of what the stop would lose', () => {
    expect(nearStop(4_000, 50_000)).toBe(true);
    expect(nearStop(12_500, 50_000)).toBe(true);
    expect(nearStop(31_000, 50_000)).toBe(false);
    // Already through the stop: closer than close.
    expect(nearStop(-100, 50_000)).toBe(true);
    // Nothing to measure against: never claimed.
    expect(nearStop(null, 50_000)).toBe(false);
    expect(nearStop(4_000, null)).toBe(false);
    expect(nearStop(4_000, -2_000)).toBe(false);
  });
});

describe('what is next on the calendar, across every market', () => {
  const at = (iso: string) => new Date(iso);
  const NOW = at('2026-11-17T11:15:00Z');
  const event = (id: string, startsAt: string, instruments: string[]) => ({
    id,
    kind: 'macro',
    title: id,
    instruments,
    startsAt: at(startsAt),
    importance: 'high' as const,
    sourceNote: null,
    sourceUrl: null,
  });
  const ANSWER = {
    events: [
      event('CPI', '2026-11-18T13:30:00Z', ['XAUTUSD', 'QQQBUSD']),
      event('Past', '2026-11-17T09:00:00Z', ['OILUSD']),
      event('EIA', '2026-11-17T15:30:00Z', ['OILUSD']),
      event('Far', '2026-12-30T15:30:00Z', ['OILUSD']),
    ],
    updatedAt: null,
    usMarket: { open: false, nextOpenAt: null, nextCloseAt: null },
  };

  it('lists the soonest still ahead, inside the week, soonest first', () => {
    expect(upcomingEvents(ANSWER, NOW).map((e) => e.id)).toEqual(['EIA', 'CPI']);
  });

  it('says when in India’s clock: today, tomorrow, or the weekday', () => {
    expect(istWhen(at('2026-11-17T15:30:00Z'), NOW)).toBe('Today 9:00 pm');
    expect(istWhen(at('2026-11-18T13:30:00Z'), NOW)).toBe('Tomorrow 7:00 pm');
    expect(istWhen(at('2026-11-20T03:45:00Z'), NOW)).toBe('Fri 9:15 am');
    // 11:45 pm IST on the 17th is still today.
    expect(istWhen(at('2026-11-17T18:15:00Z'), NOW)).toBe('Today 11:45 pm');
  });

  it('names the markets an event is for in the app’s own words', () => {
    expect(marketNames(['XAUTUSD', 'QQQBUSD', 'NOPE'])).toEqual(['Gold', 'Nasdaq 100']);
  });
});
