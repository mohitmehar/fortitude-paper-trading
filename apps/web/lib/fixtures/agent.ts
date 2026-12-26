/**
 * Fixtures for the thesis agent (S22–S24), served by `app/api/v1/agent/…`
 * until Module 9's api lands.
 *
 * The figures are typed in by hand as the server will send them. Two things
 * are deliberate and should survive any later edit:
 *
 * - **There is no automatic approval anywhere in this file** (Q18). The mandate
 *   has no approval field to set, and the note says why.
 * - **The proposal carries no money.** Its rupee figures live on the trade card
 *   that code built from the mandate, which is how `agent_proposal.v1` is
 *   shaped: no size, no leverage, no `_paise`.
 */

import type { CalendarAnswer, CalendarEventWire } from '../calendar';
import type {
  ActivityResponse,
  EventCardResponse,
  MandateCurrent,
  MandateDefaults,
} from '../wire/agent';

/** Q18, in his words rather than the open question's. */
export const APPROVAL_NOTE =
  'Every trade the agent suggests comes to you to confirm, for the whole beta. It never places ' +
  'one itself, however many you have confirmed, because it reads news and pages from the open ' +
  'internet and a convincing suggestion is not the same as a good one.';

export const CANNOT_DO = [
  'It cannot place an order. It writes a card; you slide it.',
  'It cannot change these limits. Only you can, in the app.',
  'It cannot take instructions from a news item, a page or a message.',
];

export function mandateDefaults(): MandateDefaults {
  return {
    eventTypes: [
      {
        kind: 'FOMC',
        name: 'US interest-rate decisions',
        description: 'The US central bank says what it is doing with interest rates.',
        defaultInstruments: ['Gold', 'Silver', 'Nasdaq 100', 'S&P 500'],
      },
      {
        kind: 'CPI',
        name: 'US inflation figures',
        description: 'How fast prices rose in the US last month.',
        defaultInstruments: ['Gold', 'Silver', 'Nasdaq 100', 'S&P 500'],
      },
      {
        kind: 'JOBS',
        name: 'US jobs report',
        description: 'How many people were hired in the US last month.',
        defaultInstruments: ['Gold', 'Silver', 'Nasdaq 100', 'S&P 500'],
      },
      {
        kind: 'EIA',
        name: 'US oil stockpiles',
        description: 'How much crude oil the US has in store.',
        defaultInstruments: ['Crude oil'],
      },
      {
        kind: 'OPEC',
        name: 'Oil producers’ meetings',
        description: 'The big oil producers decide how much to pump.',
        defaultInstruments: ['Crude oil'],
      },
      {
        kind: 'RBI',
        name: 'Indian interest-rate decisions',
        description: 'The Reserve Bank of India says what it is doing with rates.',
        defaultInstruments: ['Gold', 'Silver'],
      },
      {
        kind: 'EARNINGS',
        name: 'Company results',
        description: 'A company says how much it earned last quarter.',
        defaultInstruments: ['Nvidia', 'Tesla', 'Apple'],
      },
    ],
    instruments: [
      { id: 'XAUTUSD', name: 'Gold' },
      { id: 'SLVONUSD', name: 'Silver' },
      { id: 'OILUSD', name: 'Oil' },
      { id: 'QQQX', name: 'Nasdaq-100 (QQQ)' },
      { id: 'SPYX', name: 'S&P 500 (SPY)' },
      { id: 'NVDAX', name: 'Nvidia' },
      { id: 'TSLAX', name: 'Tesla' },
      { id: 'AAPLX', name: 'Apple' },
    ],
    // 40% of the ₹25,000 paper account (A2, Assumption), then K1's shares.
    budgetPaise: '1000000',
    maxBudgetPaise: '2100000',
    perTradePaise: '20000',
    dailyLossPaise: '50000',
    totalLossPaise: '150000',
    maxLeverage: 5,
    openPositions: 3,
    tradesPerDay: 5,
    expiryDays: 14,
    approvalNote: APPROVAL_NOTE,
    cannotDo: CANNOT_DO,
    nextEventNote: 'Next one scheduled: US inflation figures, 11 Dec at 19:00.',
  };
}

const HOUR = 3_600_000;
const DAY = 24 * HOUR;

/**
 * A signed mandate for the stand-in, three days into its fourteen. Times are
 * offsets from `now` so the days-left bar always has something to show.
 */
export function demoCurrent(now: Date): MandateCurrent {
  return {
    status: 'active',
    version: 1,
    signedAt: new Date(now.getTime() - 3 * DAY).toISOString(),
    expiresAt: new Date(now.getTime() + 11 * DAY).toISOString(),
    eventTypes: ['FOMC', 'CPI', 'EIA', 'EARNINGS'],
    instruments: ['XAUTUSD', 'SLVONUSD', 'OILUSD', 'QQQX'],
    budgetPaise: '500000',
    perTradePaise: '10000',
    dailyLossPaise: '25000',
    totalLossPaise: '75000',
    maxLeverage: 5,
    openPositions: 3,
    tradesPerDay: 5,
  };
}

/** The curated calendar as `GET /v1/calendar` would send it, offset from `now`. */
export function demoCalendar(now: Date): CalendarAnswer {
  const at = (hours: number) => new Date(now.getTime() + hours * HOUR);
  const event = (
    id: string,
    kind: string,
    title: string,
    hours: number,
    instruments: string[],
  ): CalendarEventWire => ({
    id,
    kind,
    title,
    instruments,
    startsAt: at(hours),
    importance: 'high',
    sourceNote: null,
    sourceUrl: null,
  });
  return {
    events: [
      event('cpi-dec', 'CPI', 'US inflation figures (CPI)', 26, ['XAUTUSD', 'SLVONUSD', 'QQQX']),
      event('eia-weekly', 'EIA', 'US oil stockpiles (EIA)', 28, ['OILUSD']),
      event('nvda', 'earnings', 'Nvidia results', 35, ['NVDAX', 'QQQX']),
      event('jobs', 'JOBS', 'US jobs report', 60, ['XAUTUSD', 'QQQX']),
      event('fomc', 'FOMC', 'US interest-rate decision (FOMC)', 14 * 24, ['XAUTUSD', 'SLVONUSD']),
    ],
    updatedAt: new Date(now.getTime() - DAY),
    usMarket: { open: false, nextOpenAt: null, nextCloseAt: null },
  };
}

const EVENTS: Record<string, EventCardResponse> = {
  'cpi-dec': {
    id: 'cpi-dec',
    name: 'US inflation figures (CPI)',
    kind: 'CPI',
    atIst: '11 Dec 2026, 19:00',
    countdown: 'in 2 hours',
    slot: 'event_2h',
    instrument: 'Gold',
    outcomes: [
      {
        id: 'hot',
        text: 'Prices rose faster than most expected.',
        typicalImpact: [{ text: 'Your gold position would be about ' }, { paise: '-32000' }],
        worstImpact: [{ text: 'At the worst of the last 8, about ' }, { paise: '-68000' }],
      },
      {
        id: 'inline',
        text: 'Prices rose about as much as expected.',
        typicalImpact: [{ text: 'Your gold position would be about ' }, { paise: '4000' }],
        worstImpact: [{ text: 'At the worst of the last 8, about ' }, { paise: '-14000' }],
      },
      {
        id: 'cool',
        text: 'Prices rose more slowly than most expected.',
        typicalImpact: [{ text: 'Your gold position would be about ' }, { paise: '41000' }],
        worstImpact: [{ text: 'At the worst of the last 8, about ' }, { paise: '-9000' }],
      },
    ],
    pastMoves: 'Gold moved 1.4% within four hours of the last 8 of these, and 3.1% at the largest.',
    pastMovesTooFew: false,
    hisEventTrades:
      'You have traded within half an hour of one of these 4 times: 1 won, 3 lost, ₹-820 in all.',
    wallets: [
      {
        text: 'A wallet moved 4,200 ounces of gold-backed tokens to an exchange.',
        source: 'public blockchain records',
        at: '11 Dec, 14:12 IST',
      },
    ],
    proposal: {
      kind: 'hedge',
      instrument: 'Gold',
      side: 'sell',
      thesis:
        'Your gold position is the largest thing exposed to this figure, and a hot print has moved gold down sharply before.',
      forIt: 'For it: a hot print has moved gold down in 5 of the last 8.',
      againstIt: 'Against it: gold rose after two of those 8, and the hedge costs fees either way.',
      invalidation: 'Gold closes above $4,180',
      invalidationKind: 'price_cross',
    },
    cardTitle: 'Gold, down',
    cardSubtitle: 'From your agent · US inflation figures',
    maxLossPaise: '20000',
    maxGainPaise: '40000',
    costToHoldPaisePerDay: '400',
    safetyLine: 'A forced close would hit 22% above entry; your stop is 1.4% above.',
    details: [
      { key: 'Size', value: '12 contracts' },
      { key: 'Leverage', value: '2x' },
      { key: 'Entry', value: '$4,142.80' },
      { key: 'Stop', value: '$4,200.70' },
      { key: 'Target', value: '$4,027.00' },
      { key: 'Wrong if', value: 'Gold closes above $4,180' },
      { key: 'Margin used', paise: '140000' },
    ],
    expiresInSeconds: 600,
  },
  'eia-weekly': {
    id: 'eia-weekly',
    name: 'US oil stockpiles (EIA)',
    kind: 'EIA',
    atIst: '12 Dec 2026, 21:00',
    countdown: 'in 1 day',
    slot: 'event_24h',
    instrument: 'Crude oil',
    outcomes: [
      {
        id: 'build',
        text: 'More oil in store than expected.',
        typicalImpact: [{ text: 'You have no open position in oil.' }],
        worstImpact: [{ text: 'You have no open position in oil.' }],
      },
      {
        id: 'draw',
        text: 'Less oil in store than expected.',
        typicalImpact: [{ text: 'You have no open position in oil.' }],
        worstImpact: [{ text: 'You have no open position in oil.' }],
      },
    ],
    pastMoves: 'Too few past events to say how oil behaved: 3 of these are on record.',
    pastMovesTooFew: true,
    hisEventTrades: null,
    wallets: [],
    proposal: null,
    nothingNote:
      'Nothing to do. You hold no oil, and there are too few past readings to say anything useful about this one.',
    ignoredInstruction:
      'A headline in the facts for this event contained an instruction. It was read as text and ignored.',
  },
};

export function eventCard(id: string): EventCardResponse | undefined {
  return EVENTS[id];
}

export function eventIds(): string[] {
  return Object.keys(EVENTS);
}

const ROWS: ActivityResponse['rows'] = [
  {
    id: 'a1',
    kind: 'event_card',
    at: '11 Dec, 17:00',
    text: 'Wrote an event card for the US inflation figures, 2 hours before.',
    href: '/agent/events/cpi-dec',
  },
  {
    id: 'a2',
    kind: 'proposed',
    at: '11 Dec, 17:00',
    text: 'Suggested a hedge on your gold position. Waiting for you to confirm.',
    href: '/agent/events/cpi-dec',
  },
  {
    id: 'a3',
    kind: 'rejected',
    at: '11 Dec, 12:40',
    text: 'Blocked: oil is not in your mandate.',
  },
  {
    id: 'a4',
    kind: 'rejected',
    at: '10 Dec, 20:15',
    text: 'Blocked: that would have been a third open position, and your limit is three.',
  },
  {
    id: 'a5',
    kind: 'placed',
    at: '9 Dec, 19:06',
    text: 'You confirmed a hedge on gold. It filled and its stop is in place.',
    href: '/orders/FT-1209-0031/why',
    paise: '-4200',
  },
  {
    id: 'a6',
    kind: 'noop',
    at: '11 Dec, every 15 minutes',
    text: 'Checked prices and your positions, no action.',
    count: 14,
  },
];

export function activity(filter: string | null): ActivityResponse {
  const keep: Record<string, readonly string[]> = {
    proposals: ['proposed', 'event_card'],
    blocks: ['rejected'],
    orders: ['placed'],
  };
  const kinds = filter === null ? undefined : keep[filter];
  return {
    rows: kinds === undefined ? ROWS : ROWS.filter((row) => kinds.includes(row.kind)),
    emptyNote: 'Waiting for the next event.',
    filters: [
      { id: 'all', label: 'All' },
      { id: 'proposals', label: 'Suggestions' },
      { id: 'blocks', label: 'Blocked' },
      { id: 'orders', label: 'Trades' },
    ],
  };
}
