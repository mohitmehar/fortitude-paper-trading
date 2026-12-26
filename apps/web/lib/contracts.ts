/**
 * The wire shapes Module 4's screens read.
 *
 * These are types only: no logic, no arithmetic, nothing that could disagree
 * with the server. Every rupee figure crosses as an **integer number of paise
 * in a string**, because JSON has no bigint and a float would lose it (R10).
 * Dollar prices and sizes cross as decimal strings for the same reason.
 *
 * Six endpoints are served here from fixtures under `lib/fixtures/` and are
 * filed for the real API in `docs/schema-requests/module-4.md`:
 *
 * | Route                           | Spec 04 name                 |
 * | ------------------------------- | ---------------------------- |
 * | `POST /api/v1/cards/preview`    | `POST /v1/cards/preview`     |
 * | `GET  /api/v1/candles`          | new (chart stack)            |
 * | `GET  /api/v1/indicators`       | new (D7: server-computed)    |
 * | `GET  /api/v1/leverage/context` | `GET /v1/leverage/context`   |
 * | `POST /api/v1/nudges`           | `GET /v1/nudges?card_id`     |
 * | `GET  /api/v1/market-context`   | `GET /v1/market-context`     |
 */

/** Integer paise, as a string. Rendered only through `<MoneyText/>`. */
export type Paise = string;

/** A decimal number as a string: a dollar price, a size, a rate. */
export type Dec = string;

export type Side = 'buy' | 'sell';

/** D3 removes trailing stops from the beta; this list is the whole beta. */
export type OrderType = 'market' | 'limit' | 'stop_limit';
export type Tif = 'GTC' | 'IOC' | 'FOK';
export type OrderFlag = 'post_only' | 'reduce_only';

export type Resolution = '1m' | '5m' | '15m' | '1h' | '4h' | '1d';

/** Which of the three order lines a drag moved. */
export type OrderLine = 'entry' | 'stop' | 'target';

// ---------------------------------------------------------------------------
// Candles and indicators
// ---------------------------------------------------------------------------

export interface CandleWire {
  /** Bar open time, seconds since the epoch, UTC. */
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
}

/** One of his own fills, or the next scheduled event, drawn on the chart. */
export interface ChartMarker {
  time: number;
  kind: 'entry' | 'exit' | 'event';
  /** "Bought", "Stopped out", "US jobs report". Never a direction to take. */
  text: string;
  /** IST wall clock, for an event marker. */
  at?: string;
}

export interface RupeeTick {
  /** The dollar price the label sits at. */
  price: Dec;
  /** The rupees a unit the label says, integer paise. */
  paise: Paise;
  level: number;
}

/** The live price for one instrument: what the chart's right edge is drawn from. */
export interface LivePriceResponse {
  symbol: string;
  /** Latest mark, as a decimal string. */
  markPrice: Dec;
  /** The same mark in rupees per unit, integer paise, worked out by the api. */
  markPaise?: Paise;
  /** Age of the price in milliseconds, as the server saw it. */
  priceAgeMs: number;
  marketOpen: boolean;
}

export interface CandlesResponse {
  symbol: string;
  resolution: Resolution;
  candles: CandleWire[];
  markers: ChartMarker[];
  /** Latest mark price, as a decimal string. */
  markPrice: Dec;
  /** The same mark in rupees per unit, integer paise, worked out by the api. */
  markPaise?: Paise;
  /**
   * Round-rupee labels for the price scale, each placed at the dollar price the
   * api's rate gives it, in three levels of detail (0 is the coarsest). Worked
   * out on the server; the chart only draws them (rule 1).
   */
  rupeeTicks?: RupeeTick[];
  tickSize: Dec;
  /** Age of the newest price in milliseconds, as the server saw it. */
  priceAgeMs: number;
  feed: 'primary' | 'backup';
  marketOpen: boolean;
  shutNote?: string;
  /**
   * Where Buy and Sell put the three lines: the live price, a stop one day's
   * typical move away, and a target at twice that. Computed by the server, so
   * the chart never derives a price from an indicator of its own.
   */
  defaults: Record<Side, { entry: Dec; stop: Dec; target: Dec }>;
  /** One day's typical move (the 14-day average true range), as a price distance. */
  typicalMove?: Dec;
  /** The same move in rupees a unit, integer paise, worked out on the server. */
  typicalMovePaise?: Paise;
  /** What the account's per-trade limit allows, as the starting rupee loss. */
  defaultMaxLossPaise: Paise;
}

/** The ten series `GET /api/v1/indicators` can return. Fixed defaults only. */
export type IndicatorKey =
  | 'sma20'
  | 'ema20'
  | 'rsi14'
  | 'macd'
  | 'macd_signal'
  | 'macd_hist'
  | 'bb_upper'
  | 'bb_middle'
  | 'bb_lower'
  | 'vwap';

export interface IndicatorsResponse {
  symbol: string;
  resolution: Resolution;
  /** The library version that computed them (`fortitude_indicators`). */
  indicatorVersion: string;
  /**
   * One array per series, aligned with `candles`, `null` where there is not
   * enough history. Computed server-side; the browser must not recompute them.
   */
  series: Partial<Record<IndicatorKey, (number | null)[]>>;
  /** Empty when every requested series is available. */
  unavailable: string[];
  /**
   * The bar open time (seconds, UTC) each value belongs to, when the server
   * sent them. Lets a chart line the values up by time rather than by index,
   * should a bar close between the candles call and this one.
   */
  times?: number[];
}

// ---------------------------------------------------------------------------
// The card preview
// ---------------------------------------------------------------------------

export interface PreviewDraft {
  instrument: string;
  side: Side;
  /**
   * The rupees he accepts losing, in paise. A screen that has a rupee *input*
   * sends `maxLossRupees` instead and lets the server scale it, so even the
   * hundred never happens in a browser.
   */
  maxLossPaise?: Paise;
  maxLossRupees?: Dec;
  /** Omitted for a market entry, in which case the mark price is used. */
  entry?: Dec;
  /** In dollars. Required unless `stopRupees` is sent. */
  stop?: Dec;
  target?: Dec;
  /**
   * The same three prices typed in rupees per unit (rule 1), as text. The
   * server turns them into dollars at the api's rate; when both forms are sent,
   * the rupees win. The browser never converts one into the other.
   */
  entryRupees?: Dec;
  stopRupees?: Dec;
  targetRupees?: Dec;
  leverage: number;
  orderType: OrderType;
  tif?: Tif;
  flags?: OrderFlag[];
  /** Days he expects to hold, for the funding inside the loss line. */
  expectedDays?: number;
  /** What backs the trade. Isolated unless he chose cross. */
  marginMode?: MarginMode;
}

/** isolated: only this trade's own money backs it. cross: his free balance does. */
export type MarginMode = 'isolated' | 'cross';

/** One option on the card's toggle, worded and measured by the server. */
export interface MarginModeOption {
  mode: MarginMode;
  title: string;
  summary: string;
  /** How far from entry the forced close sits, as a percentage string. */
  forcedClosePct: string;
  /** The most a forced close could take, integer paise, rounded up. */
  forcedCloseCanCostPaise: Paise;
}

export interface RiskCheck {
  id: number;
  name: string;
  passed: boolean;
  /** One plain sentence when it did not pass. */
  reason?: string;
  /** D2: a hard block can never be approved; the rest can become a confirm. */
  hard: boolean;
}

export interface PreviewResponse {
  /** The saved card the slide places. Absent when nothing could be sized. */
  cardId?: string;
  instrument: string;
  side: Side;
  title: string;
  contracts: string;
  leverage: number;
  maxLossPaise: Paise;
  /** What he asked to risk, scaled by the server, so a screen can pass it on. */
  requestedMaxLossPaise: Paise;
  targetGainPaise: Paise;
  fundingPerDayPaise: Paise;
  /**
   * The fees inside "most you can lose": entry fee, exit fee at the stop and
   * GST, summed on the server from the engine's rows. Absent if a row is.
   */
  feesWithGstPaise?: Paise;
  marginPaise: Paise;
  /** True when the sized loss is 1% or more below what he asked for. */
  nearestSize: boolean;
  entry: Dec;
  stop: Dec;
  target?: Dec;
  /** Entry, stop and target in rupees per unit, at the card's rate (rule 1). */
  entryPaise: Paise;
  stopPaise: Paise;
  targetPaise?: Paise;
  liquidationPrice: Dec;
  marginMode: MarginMode;
  marginModes: MarginModeOption[];
  /** `limit` when he set the entry; the card is built at that price. */
  orderType: 'market' | 'limit';
  /** True when the limit waits for its price instead of filling now. */
  rests: boolean;
  /** The line that says what does not change between the two modes. */
  sameInBoth: string;
  /** "A forced close would hit 24% below entry; your stop is 1.5% below." */
  safetyLine: string;
  /** The gap warning, when a US close or a weekend falls inside the hold. */
  gapWarning?: string;
  why: string;
  checks: RiskCheck[];
  allowed: boolean;
  /** Set when a check blocked: exactly one sentence, nothing else is shown. */
  blockReason?: string;
  /** A row is either words or integer paise, never a rupee figure as text. */
  details: { key: string; value?: string; paise?: Paise; round?: 'up' | 'down' }[];
  /** Seconds the card is good for (D7: ten minutes). */
  expiresInSeconds: number;
}

// ---------------------------------------------------------------------------
// Leverage step (Q5: the A/B winner is not chosen)
// ---------------------------------------------------------------------------

export type LeverageVariant = 'A' | 'B' | 'C' | 'D' | 'fallback';

export interface LeverageLevel {
  level: number;
  marginPaise: Paise;
  /** How far a forced close sits from entry, as a percentage string. */
  forcedCloseDistancePct: string;
  allowed: boolean;
  /** Why this level is greyed out. */
  reason?: string;
  /** True for the lowest level that keeps the 20% spare. */
  isDefault: boolean;
}

export interface LeverageOdds {
  hits: number;
  windows: number;
  /** "past daily candles", never a venue name (rule 9). */
  source: string;
}

export interface LeverageContextResponse {
  instrument: string;
  side: Side;
  variant: LeverageVariant;
  contracts: string;
  levels: LeverageLevel[];
  /** Null when there is not enough history; no percentage without the counts. */
  odds: LeverageOdds | null;
  oddsNote?: string;
  blocked?: string;
}

// ---------------------------------------------------------------------------
// Nudges (T12)
// ---------------------------------------------------------------------------

export type NudgePattern =
  | 'revenge_trade'
  | 'sizing_up_after_a_loss'
  | 'widening_the_stop'
  | 'averaging_down'
  | 'overtrading'
  | 'chasing_a_move'
  | 'trading_into_an_event'
  | 'late_night';

/**
 * A cost line in pieces, so a rupee figure inside it is still integer paise
 * rendered by `<MoneyText/>` rather than text the server formatted by hand.
 */
export type NudgeCostPart = { text: string } | { paise: Paise };

export interface NudgeWire {
  pattern: NudgePattern;
  /** One sentence. Never a direction, a price or a target. */
  text: string;
  /** From his own fills, shown only at 5 or more trades with the pattern. */
  cost?: NudgeCostPart[];
  source: 'ai' | 'fixed';
  /** Two or three plain reasons, from code. Absent on the fixture path. */
  reasons?: string[];
  /** He asked for fewer of these; it shows only because it has a cost line. */
  fewer?: boolean;
  /** The soft choices the api accepts for it. */
  actions?: ('go_ahead' | 'wait_30' | 'cancel')[];
}

export interface NudgesResponse {
  nudges: NudgeWire[];
}

// ---------------------------------------------------------------------------
// Market context (T6)
// ---------------------------------------------------------------------------

export interface MarketContextResponse {
  instrument: string;
  name: string;
  /** 24-hour move in basis points: 85 = +0.85%. Integer, so never a float. */
  move24hBps: number;
  /** The same move in rupees a unit, integer paise, worked out on the server. */
  move24hPaise?: Paise;
  marketOpen: boolean;
  shutNote?: string;
  nextEvent: {
    name: string;
    kind: string;
    /** IST label, "10 Dec, 19:00 IST". */
    at: string;
    /** Hours to go, in tenths. */
    inHours: number;
    /** UTC ISO-8601, for a live countdown. */
    startsAt?: string;
  } | null;
  /** Shown when the hand-curated calendar is more than 8 days old. */
  calendarNote?: string;
  /**
   * The US cash session (NYSE hours and holidays, from the api's
   * `market_hours`), whatever this instrument's own hours are. Absent when the
   * calendar could not be read.
   */
  usMarket?: { open: boolean; nextOpenAt?: string; nextCloseAt?: string };
}

// ---------------------------------------------------------------------------
// Option A sizing (`docs/design/kisa/trade-options.html`)
// ---------------------------------------------------------------------------

/**
 * What the ticket sends for Option A. No stop and no rupee loss: the rupees at
 * the stop are his per-trade limit, and the engine places the stop where
 * losing them on capital x leverage puts it. Either amount left out takes the
 * configured default.
 */
export interface SizedDraft {
  instrument: string;
  side: Side;
  capitalPaise?: Paise;
  leverage?: number;
  targetMultiple: TargetMultiple;
  /** A limit price, in dollars (the chart); absent for a market order. */
  entry?: Dec;
  /** A limit price he typed in rupees a unit (the ticket, the chat). */
  entryRupees?: string;
}

export type TargetMultiple = '1.5' | '2' | '3';
export const TARGET_MULTIPLES: readonly TargetMultiple[] = ['1.5', '2', '3'];

/** How many of the last days moved that far, for this trade's question. */
export type PastDays =
  | { kind: 'known'; count: number; days: number; pct: Dec }
  | { kind: 'not_enough_history'; daysFound: number; days: number; message: string; pct: Dec };

export interface SizedResponse {
  /** The card, built and checked exactly as any other. */
  preview: PreviewResponse;
  capitalPaise: Paise;
  leverage: number;
  /** Capital x leverage, before sizing rounds the contracts down. */
  positionPaise: Paise;
  targetMultiple: TargetMultiple;
  /** How far the stop and the target are from the entry, in percent. */
  stopPct: Dec;
  targetPct?: Dec;
  stopHit: PastDays;
  targetReached: PastDays | null;
  choices: {
    capitalMinPaise: Paise;
    capitalMaxPaise: Paise;
    capitalStepPaise: Paise;
    defaultCapitalPaise: Paise;
    defaultLeverage: number;
  };
}
