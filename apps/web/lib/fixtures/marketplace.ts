/**
 * Fixtures for the strategy marketplace (S17–S19), served by
 * `app/api/v1/strategies/…` until Module 7's api lands.
 *
 * Every figure is typed in by hand as the server will send it: integer paise in
 * a string, signed the way `fortitude_worker.lab.metrics` signs it — worst
 * month negative, **deepest fall a positive magnitude**, return signed. The
 * robustness lines are the gate's own wording
 * (`fortitude_worker.lab.gate.ratio_phrase`), in counts.
 *
 * Nothing here is a real result. Q21 is explicit that **no strategy has passed
 * the robustness gate on real prices**, so these are the shapes of an answer,
 * not an answer.
 */

import type {
  EquityCurve,
  ListingStatus,
  MarketplaceResponse,
  RuleLine,
  StrategyCardResponse,
  StrategyRow,
  SwitchOnDefaults,
} from '../wire/marketplace';

/** D5 + M1: Candidate and Retired never reach a trader. */
const VISIBLE: readonly ListingStatus[] = ['Paper', 'Listed', 'Watch'];

const PAST_RESULTS_LINE = 'Past results with costs included. They are not a forecast.';

/** A card without the figures that are copied from the row, so they cannot drift. */
type CardSeed = Omit<
  StrategyCardResponse,
  'worstMonthPaise' | 'deepestFallPaise' | 'returnPaise' | 'trades' | 'pastResultsLine'
>;

interface Entry {
  /**
   * `watchReason` is the fixture's own, not a wire field: `list_strategies`
   * sends no per-row "cannot be switched on" sentence. It becomes the card's
   * `switch_on_reason`, which is where the api carries it.
   */
  row: StrategyRow & { watchReason?: string };
  card: CardSeed;
  switchOn: SwitchOnDefaults;
}

/** A gentle rising curve with one obvious fall, pre-scaled 0–1000 (no money here). */
function curve(caption: string, dip: [number, number]): EquityCurve {
  const ys = [
    120, 210, 180, 300, 360, 430, 520, 610, 700, 640, 520, 400, 330, 290, 360, 470, 580, 690, 800,
    880, 1000,
  ];
  return {
    points: ys.map((y, index) => ({ x: Math.round((index * 1000) / (ys.length - 1)), y })),
    deepestFallFrom: dip[0],
    deepestFallTo: dip[1],
    caption,
  };
}

const GOLD_RULES: RuleLine[] = [
  { kind: 'when', text: 'When price is above the 100-day average and closes at a new 20-day high' },
  { kind: 'then', text: 'Buy gold' },
  { kind: 'stop', text: 'Stop 3% below entry' },
  { kind: 'signal_exit', text: 'Also exit when price is below the 50-day average' },
];

const DIP_RULES = (what: string): RuleLine[] => [
  { kind: 'when', text: 'When price falls 2% or more in 1 day and is above the 200-day average' },
  { kind: 'then', text: `Buy ${what}` },
  { kind: 'stop', text: 'Stop 2% below entry' },
  { kind: 'target', text: 'Target 3% above entry' },
  { kind: 'time_exit', text: 'Also exit after 7 days' },
];

const SILVER_RULES: RuleLine[] = [
  { kind: 'when', text: 'When RSI(14) is below 30 and price is above the 200-day average' },
  { kind: 'then', text: 'Buy silver' },
  { kind: 'stop', text: 'Stop 4% below entry' },
  { kind: 'target', text: 'Target 6% above entry' },
];

/** The api's own sentence (`copy.SWITCH_ON_AUTOMATIC_NOTE`), for the stand-in. */
export const AUTOMATIC_NOTE =
  'It places paper trades by itself, inside the limits you sign here. Every trade has a ' +
  'stop and passes the same checks.';

function switchOnFor(
  slug: string,
  name: string,
  instrument: string,
  version: number,
): SwitchOnDefaults {
  return {
    slug,
    name,
    instrument,
    version,
    // K1 and M3 defaults on a ₹25,000 paper account: budget ₹10,000, 2% a
    // trade, 5% a day, 15% in total. Every figure is the server's.
    budgetPaise: '1000000',
    maxBudgetPaise: '2100000',
    perTradePaise: '20000',
    perTradeCapPaise: '20000',
    dailyLossPaise: '50000',
    dailyLossCapPaise: '50000',
    totalLossPaise: '150000',
    worstDayPaise: '50000',
    expiryDays: 30,
    // D14: both choices are his from the start.
    automaticUnlocked: true,
    automaticNote: AUTOMATIC_NOTE,
  };
}

const ENTRIES: readonly Entry[] = [
  {
    row: {
      slug: 'dip-nasdaq100',
      name: 'Buy the dip on the Nasdaq 100',
      instrument: 'Nasdaq 100',
      status: 'Listed',
      statusLabel: 'Listed',
      version: 3,
      worstMonthPaise: '-174000',
      deepestFallPaise: '260000',
      returnPaise: '310000',
      robustnessLine: '1 in 8 resamples of the trades ended in a loss',
      trades: 46,
      robustnessBps: 8800,
    },
    card: {
      slug: 'dip-nasdaq100',
      name: 'Buy the dip on the Nasdaq 100',
      instrument: 'Nasdaq 100',
      version: 3,
      status: 'Listed',
      statusLabel: 'Listed',
      rules: DIP_RULES('the Nasdaq 100'),
      replicates: {
        idea: 'Buying a short, sharp fall while the long-term trend is still up.',
        url: 'https://en.wikipedia.org/wiki/Mean_reversion_(finance)',
      },
      referenceLine: 'On a ₹25,000 account risking ₹500 a trade, over 3 years.',
      gateStatus: 'passed',
      robustnessLines: [
        '1 in 11 reshuffles of the trade order ran into the 15% loss limit',
        '1 in 8 resamples of the trades ended in a loss',
      ],
      curve: curve('Deepest fall ₹2,600, between Mar 2024 and Jun 2024', [8, 13]),
      period: '4 Nov 2023 to 4 Nov 2026',
      feesPaise: '41200',
      fundingPaise: '63800',
      slippagePaise: '18400',
      notes: [],
      stamp: 'Daily closes from exchange price history · lab 0.3.1 · computed 6 Nov 2026',
      canSwitchOn: true,
    },
    switchOn: switchOnFor('dip-nasdaq100', 'Buy the dip on the Nasdaq 100', 'Nasdaq 100', 3),
  },
  {
    row: {
      slug: 'gold-trend',
      name: 'Gold trend-follower',
      instrument: 'Gold',
      status: 'Paper',
      statusLabel: 'Paper, day 6 of 14',
      version: 1,
      worstMonthPaise: '-210000',
      deepestFallPaise: '340000',
      returnPaise: '480000',
      robustnessLine: '1 in 5 resamples of the trades ended in a loss',
      trades: 38,
      robustnessBps: 8200,
    },
    card: {
      slug: 'gold-trend',
      name: 'Gold trend-follower',
      instrument: 'Gold',
      version: 1,
      status: 'Paper',
      statusLabel: 'Paper, day 6 of 14',
      paperNote: 'The 14-day forward check is not finished.',
      rules: GOLD_RULES,
      replicates: {
        idea: 'Trend following: hold gold while its price is above its long-term average and breaking to new highs.',
        url: 'https://en.wikipedia.org/wiki/Trend_following',
      },
      referenceLine: 'On a ₹25,000 account risking ₹500 a trade, over 3 years.',
      gateStatus: 'passed',
      robustnessLines: [
        '1 in 6 reshuffles of the trade order ran into the 15% loss limit',
        '1 in 5 resamples of the trades ended in a loss',
      ],
      curve: curve('Deepest fall ₹3,400, between Aug 2024 and Nov 2024', [8, 13]),
      period: '4 Nov 2023 to 4 Nov 2026',
      feesPaise: '36400',
      fundingPaise: '91200',
      slippagePaise: '21800',
      notes: ['Funding is estimated for part of this period.'],
      stamp: 'Daily closes from exchange price history · lab 0.3.1 · computed 6 Nov 2026',
      canSwitchOn: true,
    },
    switchOn: switchOnFor('gold-trend', 'Gold trend-follower', 'Gold', 1),
  },
  {
    row: {
      slug: 'dip-sp500',
      name: 'Buy the dip on the S&P 500',
      instrument: 'S&P 500',
      status: 'Listed',
      statusLabel: 'Listed',
      version: 2,
      worstMonthPaise: '-228000',
      deepestFallPaise: '290000',
      // The largest return on the screen, and it sorts last of the three that
      // can be switched on. That is the point of the order (M1).
      returnPaise: '640000',
      robustnessLine: '1 in 4 resamples of the trades ended in a loss',
      trades: 52,
      robustnessBps: 7600,
    },
    card: {
      slug: 'dip-sp500',
      name: 'Buy the dip on the S&P 500',
      instrument: 'S&P 500',
      version: 2,
      status: 'Listed',
      statusLabel: 'Listed',
      rules: DIP_RULES('the S&P 500'),
      replicates: {
        idea: 'Buying a short, sharp fall while the long-term trend is still up.',
        url: 'https://en.wikipedia.org/wiki/Mean_reversion_(finance)',
      },
      referenceLine: 'On a ₹25,000 account risking ₹500 a trade, over 3 years.',
      gateStatus: 'passed',
      robustnessLines: [
        '1 in 5 reshuffles of the trade order ran into the 15% loss limit',
        '1 in 4 resamples of the trades ended in a loss',
      ],
      curve: curve('Deepest fall ₹2,900, between Apr 2025 and Jul 2025', [8, 13]),
      period: '4 Nov 2023 to 4 Nov 2026',
      feesPaise: '46800',
      fundingPaise: '71400',
      slippagePaise: '20900',
      notes: [],
      stamp: 'Daily closes from exchange price history · lab 0.3.1 · computed 6 Nov 2026',
      canSwitchOn: true,
    },
    switchOn: switchOnFor('dip-sp500', 'Buy the dip on the S&P 500', 'S&P 500', 2),
  },
  {
    row: {
      slug: 'silver-reversion',
      name: 'Silver mean reversion',
      instrument: 'Silver',
      status: 'Watch',
      statusLabel: 'Watch (the desk is watching it)',
      version: 4,
      worstMonthPaise: '-312000',
      deepestFallPaise: '510000',
      returnPaise: '-86000',
      robustnessLine: '2 in 5 resamples of the trades ended in a loss',
      trades: 31,
      robustnessBps: 6000,
      // `watchReason`, not `blockedReason`: the marketplace row carries no
      // such field on the wire, and the card's `switch_on_reason` is where the
      // sentence belongs.
      watchReason: 'New switch-ons are paused while the desk watches this strategy.',
    },
    card: {
      slug: 'silver-reversion',
      name: 'Silver mean reversion',
      instrument: 'Silver',
      version: 4,
      status: 'Watch',
      statusLabel: 'Watch (the desk is watching it)',
      rules: SILVER_RULES,
      replicates: {
        idea: 'Buying an oversold reading while the long-term trend is still up.',
        url: 'https://en.wikipedia.org/wiki/Relative_strength_index',
      },
      referenceLine: 'On a ₹25,000 account risking ₹500 a trade, over 3 years.',
      gateStatus: 'did_not_pass',
      robustnessLines: [
        'Did not pass the safety check',
        'Did not pass: Not positive once costs are doubled',
        'Did not pass: 2 of 6 blocks positive after costs (needs 4)',
      ],
      curve: curve('Deepest fall ₹5,100, between Jan 2025 and Aug 2025', [8, 13]),
      period: '4 Nov 2023 to 4 Nov 2026',
      feesPaise: '28900',
      fundingPaise: '54300',
      slippagePaise: '14100',
      notes: [],
      stamp: 'Daily closes from exchange price history · lab 0.3.1 · computed 6 Nov 2026',
      canSwitchOn: false,
      switchOnReason: 'This strategy did not pass the safety check.',
    },
    switchOn: switchOnFor('silver-reversion', 'Silver mean reversion', 'Silver', 4),
  },
  {
    // Candidate: the desk is still testing it, so no trader ever sees it.
    row: {
      slug: 'oil-breakout',
      name: 'Oil breakout',
      instrument: 'Crude oil',
      status: 'Candidate',
      statusLabel: 'Candidate',
      version: 1,
      worstMonthPaise: '-98000',
      deepestFallPaise: '180000',
      returnPaise: '120000',
      robustnessLine: '1 in 3 resamples of the trades ended in a loss',
      trades: 12,
      robustnessBps: 9900,
    },
    card: {
      slug: 'oil-breakout',
      name: 'Oil breakout',
      instrument: 'Crude oil',
      version: 1,
      status: 'Candidate',
      statusLabel: 'Candidate',
      rules: [
        { kind: 'when', text: 'When price closes at a new 10-day high' },
        { kind: 'then', text: 'Buy oil' },
        { kind: 'stop', text: 'Stop 3% below entry' },
      ],
      replicates: {
        idea: 'Breakout: buying a new high in the hope the move continues.',
        url: 'https://en.wikipedia.org/wiki/Breakout_(technical_analysis)',
      },
      referenceLine: 'On a ₹25,000 account risking ₹500 a trade, over 3 years.',
      gateStatus: 'not_run',
      robustnessLines: ['The safety check has not been run'],
      curve: curve('Deepest fall ₹1,800, between Feb 2026 and Apr 2026', [8, 13]),
      period: '4 Nov 2023 to 4 Nov 2026',
      feesPaise: '9800',
      fundingPaise: '14200',
      slippagePaise: '4100',
      notes: [],
      stamp: 'Daily closes from exchange price history · lab 0.3.1 · computed 6 Nov 2026',
      canSwitchOn: false,
      switchOnReason: 'This strategy is not on offer yet.',
    },
    switchOn: switchOnFor('oil-breakout', 'Oil breakout', 'Crude oil', 1),
  },
];

/**
 * M1's order: **robustness first, then the smaller deepest fall, then name.**
 * Return is never a key, and there are no ranks or "best" labels anywhere.
 *
 * This runs on the server (the route handler and the server component that
 * renders S17). Comparing two integer paise strings by length then digits keeps
 * even that from going through a float.
 */
export function marketplaceOrder(rows: readonly StrategyRow[]): StrategyRow[] {
  return [...rows].sort((a, b) => {
    if (a.robustnessBps !== b.robustnessBps) return b.robustnessBps - a.robustnessBps;
    const fall = comparePaise(a.deepestFallPaise, b.deepestFallPaise);
    if (fall !== 0) return fall;
    return a.name.localeCompare(b.name);
  });
}

/** -1, 0 or 1 for two non-negative integer paise strings. No arithmetic. */
export function comparePaise(a: string, b: string): number {
  if (a.length !== b.length) return a.length - b.length;
  return a === b ? 0 : a < b ? -1 : 1;
}

function withoutWatchReason(row: StrategyRow & { watchReason?: string }): StrategyRow {
  const copy: StrategyRow & { watchReason?: string } = { ...row };
  delete copy.watchReason;
  return copy;
}

export function marketplace(): MarketplaceResponse {
  const rows = marketplaceOrder(
    // `watchReason` is the fixture's own and never crosses the wire, so it is
    // dropped here rather than being carried into a `StrategyRow`.
    ENTRIES.map((e) => withoutWatchReason(e.row)).filter((r) => VISIBLE.includes(r.status)),
  );
  const listed = rows.filter((r) => r.status === 'Listed').length;
  return { strategies: rows, note: listed < 2 ? 'More strategies are coming.' : undefined };
}

export function strategyCard(slug: string): StrategyCardResponse | undefined {
  const entry = ENTRIES.find((e) => e.row.slug === slug);
  if (entry === undefined) return undefined;
  const { row, card } = entry;
  return {
    ...card,
    worstMonthPaise: row.worstMonthPaise,
    deepestFallPaise: row.deepestFallPaise,
    returnPaise: row.returnPaise,
    trades: row.trades,
    pastResultsLine: PAST_RESULTS_LINE,
    // Watch blocks a switch-on even when the gate passed (M1, discuss 3), and
    // "too few trades to judge" blocks it whatever the gate said (M2).
    ...(row.watchReason !== undefined
      ? { canSwitchOn: false, switchOnReason: row.watchReason }
      : {}),
    ...(row.trades < 30 ? { canSwitchOn: false, switchOnReason: 'Too few trades to judge.' } : {}),
  };
}

export function switchOnDefaults(slug: string): SwitchOnDefaults | undefined {
  return ENTRIES.find((e) => e.row.slug === slug)?.switchOn;
}

/** The slugs a trader may open. A Candidate or Retired slug is a 404 for him. */
export function visibleSlugs(): string[] {
  return ENTRIES.filter((e) => VISIBLE.includes(e.row.status)).map((e) => e.row.slug);
}
