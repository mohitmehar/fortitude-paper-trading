/**
 * Static fixtures for the screen shells.
 *
 * Module 2 replaces this whole module with the real API client (the generated
 * client in `apps/web/lib/api`). Until then every screen renders from here so
 * there is something honest to look at with no backend. Nothing in this file is
 * a real price, balance or order.
 *
 * Rupee figures are integer paise (R10). Dollar prices and contract counts are
 * pre-formatted strings, exactly as the server will send them (`Decimal`
 * serialised as strings). The web app does no money arithmetic: every figure
 * below is typed in by hand and is consistent only because someone checked it.
 */

import type { TradeCardData } from '@fortitude/ui';

export type Direction = 'up' | 'down';
export type Owner = 'manual' | 'strategy' | 'agent';
export type PositionStatus =
  'protected' | 'partly_filled' | 'entry_open' | 'closing' | 'stop_missing';

// ---------------------------------------------------------------------------
// Account (S11 balance strip). Account = In use + Free, to the paisa.
// ---------------------------------------------------------------------------
export const account = {
  accountPaise: 2_500_000n, // Rs 25,000 starting balance
  inUsePaise: 400_000n, // Rs 4,000
  freePaise: 2_100_000n, // Rs 21,000
  /** Amber below 20% free (risk check 4). Computed by the server. */
  lowFree: false,
  defaultRiskPaise: 50_000n, // Rs 500 a trade
} as const;

export const user = {
  unreadAlerts: 2,
  /**
   * The admin's global kill switch (Z1). False here, so the screens look the
   * way they normally do; set it true to see the banner every signed-in screen
   * carries while trading is paused.
   */
  tradingPaused: false,
} as const;

// ---------------------------------------------------------------------------
// Instruments (S11 tiles). Prices are rupees; the server converts at its rate.
// ---------------------------------------------------------------------------
export interface InstrumentTile {
  id: string;
  /** What the ticker strip shows: the short name a trader types. */
  symbol: string;
  name: string;
  pricePaise: bigint;
  /** 24-hour move in basis points: 85 = +0.85%. Integer, so no float. */
  changeBps: number;
  market: 'open' | 'shut';
  shutNote?: string;
}

/** The eight beta instruments, in ticker order. */
export const instruments: readonly InstrumentTile[] = [
  {
    id: 'gold',
    symbol: 'Gold',
    name: 'Gold',
    pricePaise: 20_861_676n,
    changeBps: 85,
    market: 'open',
  },
  {
    id: 'silver',
    symbol: 'Silver',
    name: 'Silver',
    pricePaise: 253_703n,
    changeBps: -120,
    market: 'open',
  },
  {
    id: 'crude',
    symbol: 'Oil',
    name: 'Crude oil',
    pricePaise: 611_989n,
    changeBps: 40,
    market: 'open',
  },
  {
    id: 'qqqx',
    symbol: 'QQQX',
    name: 'Nasdaq 100',
    pricePaise: 4_119_960n,
    changeBps: -5,
    market: 'shut',
    shutNote: 'US market shut',
  },
  {
    id: 'spyx',
    symbol: 'SPYX',
    name: 'S&P 500',
    pricePaise: 4_730_448n,
    changeBps: 12,
    market: 'shut',
    shutNote: 'US market shut',
  },
  {
    id: 'nvdax',
    symbol: 'NVDAX',
    name: 'Nvidia',
    pricePaise: 1_120_062n,
    changeBps: 15,
    market: 'shut',
    shutNote: 'US market shut',
  },
  {
    id: 'tslax',
    symbol: 'TSLAX',
    name: 'Tesla',
    pricePaise: 2_140_044n,
    changeBps: 210,
    market: 'shut',
    shutNote: 'US market shut',
  },
  {
    id: 'aaplx',
    symbol: 'AAPLX',
    name: 'Apple',
    pricePaise: 1_889_844n,
    changeBps: -35,
    market: 'shut',
    shutNote: 'US market shut',
  },
];

// ---------------------------------------------------------------------------
export interface Position {
  id: string;
  instrument: string;
  direction: Direction;
  owner: Owner;
  status: PositionStatus;
  statusNote?: string;
  pnlNowPaise: bigint;
  ifStopPaise: bigint;
  atTargetPaise: bigint;
  /** Behind a tap: contracts, leverage and dollar prices. */
  details: { key: string; value: string }[];
  /** Module 4: what the instrument is called in the catalogue. */
  instrumentId: string;
  /** The stop and the live price, so "away from price" can be judged. */
  stopPrice: string;
  markPrice: string;
  /** What closing now would realise, computed by the server. */
  closeResultPaise: bigint;
  /** Funding paid so far on this position; one line behind a tap. */
  fundingPaidPaise: bigint;
  /** Age of the price these figures are drawn from, in milliseconds. */
  priceAgeMs: number;
}

export const positions: readonly Position[] = [
  {
    id: 'pos-1',
    instrument: 'Gold',
    direction: 'up',
    owner: 'manual',
    status: 'protected',
    pnlNowPaise: 21_800n,
    ifStopPaise: -50_000n,
    atTargetPaise: 100_000n,
    details: [
      { key: 'Contracts', value: '30' },
      { key: 'Leverage', value: '3x' },
      { key: 'Entry', value: '$2,501.40' },
      { key: 'Now', value: '$2,506.10' },
      { key: 'Stop', value: '$2,463.90' },
      { key: 'Target', value: '$2,576.40' },
    ],
    instrumentId: 'gold',
    stopPrice: '2463.90',
    markPrice: '2506.10',
    closeResultPaise: 21_800n,
    fundingPaidPaise: 1_400n,
    priceAgeMs: 1_200,
  },
  {
    id: 'pos-2',
    instrument: 'Silver',
    direction: 'down',
    owner: 'strategy',
    status: 'partly_filled',
    statusNote: 'Partly filled: 12 of 30. Stop covers 12.',
    pnlNowPaise: -4_200n,
    ifStopPaise: -20_000n,
    atTargetPaise: 40_000n,
    details: [
      { key: 'Contracts', value: '12 of 30' },
      { key: 'Leverage', value: '2x' },
      { key: 'Entry', value: '$30.42' },
      { key: 'Now', value: '$30.47' },
      { key: 'Stop', value: '$31.10' },
      { key: 'Target', value: '$29.06' },
    ],
    instrumentId: 'silver',
    stopPrice: '31.10',
    markPrice: '30.47',
    closeResultPaise: -4_200n,
    fundingPaidPaise: 900n,
    // Over 10 s: this row shows "Price 14 s old" and greys its figures, and
    // closing is still allowed, because closing reduces risk (rule 11).
    priceAgeMs: 14_000,
  },
];

export interface OrderRow {
  id: string;
  instrument: string;
  summary: string;
  state: string;
  placedAt: string;
}

export const orders: readonly OrderRow[] = [
  {
    id: 'FT-1124-0047',
    instrument: 'Silver',
    summary: 'Entry, 18 contracts still open',
    state: 'Entry open',
    placedAt: '14:02:11',
  },
  {
    id: 'FT-1124-0047-S',
    instrument: 'Silver',
    summary: 'Stop, covers 12 contracts',
    state: 'Resting',
    placedAt: '14:02:12',
  },
  {
    id: 'FT-1124-0047-T',
    instrument: 'Silver',
    summary: 'Target, covers 12 contracts',
    state: 'Resting',
    placedAt: '14:02:12',
  },
];

export interface ClosedTrade {
  id: string;
  instrument: string;
  direction: Direction;
  resultPaise: bigint;
  reason: string;
  closedAt: string;
}

export const closedTrades: readonly ClosedTrade[] = [
  {
    id: 'FT-1024-0031',
    instrument: 'Crude oil',
    direction: 'up',
    resultPaise: 96_000n,
    reason: 'Target reached',
    closedAt: '29 Oct, 17:40',
  },
  {
    id: 'FT-1024-0022',
    instrument: 'Gold',
    direction: 'down',
    resultPaise: -52_000n,
    reason: 'Stop filled Rs 20 worse than planned',
    closedAt: '24 Oct, 21:05',
  },
];

// ---------------------------------------------------------------------------
// The trade card (S13)
// ---------------------------------------------------------------------------
export const tradeCard: TradeCardData = {
  title: 'Gold, up',
  subtitle: 'Your trade · manual',
  status: { label: 'Ready to place', tone: 'info' },
  maxLossPaise: 50_000n,
  maxGainPaise: 100_000n,
  gapWarning: 'Could be more if the price jumps past your stop while the US market is shut',
  costToHoldPaisePerDay: 500n,
  why: { text: 'You chose gold up. Stop at one day’s typical move.', aiFilled: false },
  safety: {
    text: 'A forced close would hit 24% below entry; your stop is 1.5% below.',
    protected: true,
  },
  details: [
    { key: 'Size', value: '30 contracts' },
    { key: 'Leverage', value: '3x' },
    { key: 'Margin used', value: '₹4,000' },
    { key: 'Entry', value: '$2,501.40' },
    { key: 'Stop', value: '$2,463.90' },
    { key: 'Target', value: '$2,576.40' },
    { key: 'Fees + GST', value: '$0.94' },
    { key: 'Rate', value: '₹83.40 per $1' },
  ],
  expiresInSeconds: 552, // 9:12
};

/** The same card from a plain-words rule: the Why is AI-worded, so it is amber. */
export const tradeCardFromRule: TradeCardData = {
  ...tradeCard,
  subtitle: 'From your rule · buy gold on 2% falls',
  why: { text: 'Gold fell 2% today; your rule buys on 2% falls.', aiFilled: true },
};

// ---------------------------------------------------------------------------
// The simple ticket (S14). Order types follow DECISIONS D3: no trailing stop.
// ---------------------------------------------------------------------------
export const ticket = {
  instruments: instruments
    .filter((i) => i.market === 'open')
    .map((i) => ({ id: i.id, name: i.name })),
  defaultInstrument: 'gold',
  defaultDirection: 'up' as Direction,
  /** Pre-filled by code: rupee loss, a stop at one day's typical move, 2x target. */
  maxLossRupees: '500',
  stopPrice: '2463.90',
  targetPrice: '2576.40',
  maxLeverage: 5,
  preview: { maxLossPaise: 50_000n, maxGainPaise: 100_000n },
} as const;

// ---------------------------------------------------------------------------
// STOP (S26)
// ---------------------------------------------------------------------------
export const stopScreen = {
  openPositions: positions.length,
  restingOrders: orders.length,
  /** What "Close all" would realise at today's prices, shown before any tap. */
  closeAllResultPaise: 17_600n,
} as const;

// ---------------------------------------------------------------------------
// The workspace (S11). Widgets, the assistant rail and the ticker strip.
// Words and figures are typed in by hand, as the server will send them.
// ---------------------------------------------------------------------------
export const traderInitials = 'MJ';
export const traderName = 'Asha Rao';

export const marketStatus = { label: 'US stocks shut', tone: 'neutral' } as const;

export const workspaces = [{ id: 'gold', name: 'Gold workspace', widgetCount: 5 }] as const;

export interface RuleCondition {
  id: string;
  text: string;
  met: boolean;
  /** The live value, formatted by the server: "-2.1%", "Open". */
  live: string;
}

export const ruleLogic = {
  name: 'Buy gold when it falls',
  sentence: 'Buy gold when it falls 2% in a day, the dollar is steady and the market is open.',
  conditions: [
    { id: 'c1', text: 'Gold is down 2% or more today', met: true, live: '-2.1%' },
    { id: 'c2', text: 'The dollar is not rising fast', met: false, live: '+0.4%' },
    { id: 'c3', text: 'The market is open', met: true, live: 'Open' },
  ] satisfies RuleCondition[],
  /** What the assistant filled in because the trader did not say. */
  filledInCount: 2,
} as const;

export interface Signal {
  id: string;
  instrument: string;
  met: number;
  total: number;
  /** IST wall-clock time of the last check. */
  checkedAt: string;
}

export const signals: readonly Signal[] = [
  { id: 's1', instrument: 'Gold', met: 2, total: 3, checkedAt: '14:02:11' },
  { id: 's2', instrument: 'Silver', met: 1, total: 3, checkedAt: '14:02:11' },
  { id: 's3', instrument: 'Oil', met: 0, total: 3, checkedAt: '14:02:09' },
];

export const backtest = {
  /** Worst case first (PRD principle 5), after fees and funding. */
  worstDropPaise: -340_000n,
  worstMonthPaise: -210_000n,
  returnPaise: 480_000n,
  /** Pre-formatted by the server. */
  winRate: '55%',
  trades: 38,
  trustLine: '38 trades is a first look, not proof.',
} as const;

/** The assumptions the assistant filled in for the rule: amber until confirmed. */
export interface Assumption {
  id: string;
  label: string;
  /** Words before the figure, or the whole value when there is no figure. */
  text: string;
  /** Rupees, as integer paise, rendered through MoneyText. */
  paise?: bigint;
  suffix?: string;
}

export const assumptions: readonly Assumption[] = [
  { id: 'a1', label: 'Stop', text: '1.5% below your entry' },
  {
    id: 'a2',
    label: 'Most you risk',
    text: '',
    paise: account.defaultRiskPaise,
    suffix: ' a trade',
  },
];

export const assistant = {
  userMessage: 'Buy gold when it falls 2% in a day.',
  workedFor: 'Worked for 4.1s',
  steps: [
    'Read your rule and split it into conditions',
    'Checked it against live gold prices',
    'Filled in the 2 things you did not say',
  ],
  reply:
    'I turned that into a rule with three conditions. You did not give a stop or an amount to risk, so I filled in two. They are amber until you confirm them.',
  proposal: {
    title: 'Gold, up',
    maxLossPaise: 50_000n,
    maxGainPaise: 100_000n,
  },
} as const;

export const footerFigures = [
  { label: 'Gold', paise: 20_845_000n },
  { label: 'Open trades', count: 2 },
] as const;
