/**
 * @fortitude/schemas - the strategy spec contract.
 *
 * `json/strategy_spec.v1.json` is the single definition. Python loads that same
 * file; these TypeScript types mirror it so the web app gets autocomplete and
 * compile-time checking when it renders the read-back card.
 *
 * If you change the schema, change these types in the same commit. The test
 * beside this file assigns the worked example to `StrategySpec`, so the two
 * drifting apart fails the build rather than surfacing in production.
 */

import schema from '../../json/strategy_spec.v1.json';

export const strategySpecSchema = schema;

export type Venue = 'OTHER' | 'DELTA' | 'MOCHA';
export type Timeframe = '1m' | '5m' | '15m' | '30m' | '1h' | '4h' | '12h' | '1d';
export type Direction = 'long' | 'short';
export type UnderlyingClass = 'CRYPTO' | 'COMMODITY' | 'INDEX' | 'FX';

export type PriceField = 'open' | 'high' | 'low' | 'close' | 'mark' | 'index';
export type SeriesField = 'volume' | 'turnover' | 'open_interest' | 'funding_rate' | 'basis';
export type IndicatorSource = 'open' | 'high' | 'low' | 'close' | 'mark';

export type Universe =
  | { type: 'symbols'; symbols: string[] }
  | { type: 'watchlist'; id: string }
  | { type: 'class'; underlying_class: UnderlyingClass; top_by_volume?: number };

// --- operands ----------------------------------------------------------------

export type IndicatorOperand =
  | { indicator: 'sma' | 'ema'; period: number; source?: IndicatorSource; multiplier?: number }
  | { indicator: 'sma_volume'; period: number; multiplier?: number }
  | { indicator: 'rsi'; period: number; source?: IndicatorSource }
  | {
      indicator: 'macd';
      output: 'macd' | 'signal' | 'histogram';
      fast?: number;
      slow?: number;
      signal?: number;
      source?: IndicatorSource;
    }
  | {
      indicator: 'bollinger';
      period: number;
      band: 'upper' | 'middle' | 'lower';
      std_dev?: number;
      source?: IndicatorSource;
    }
  | { indicator: 'atr'; period: number; multiplier?: number }
  | { indicator: 'vwap'; multiplier?: number; anchor?: 'utc_day' };

export type Operand =
  { price: PriceField } | { field: SeriesField } | { const: number } | IndicatorOperand;

export type ComparisonOperator = '>' | '>=' | '<' | '<=' | '==' | 'crosses_above' | 'crosses_below';

export interface Comparison {
  left: Operand;
  op: ComparisonOperator;
  right: Operand;
}

export type ConditionGroup = { all: Condition[] } | { any: Condition[] };

export type Condition = Comparison | ConditionGroup;

// --- exits -------------------------------------------------------------------

export type ExitCondition =
  | { take_profit_pct: number }
  | { stop_loss_pct: number }
  | { stop_loss_atr: number; atr_period?: number }
  | { trailing_stop_pct: number }
  | { max_holding_hours: number }
  | { max_holding_bars: number }
  | { funding_exceeds_bps: number }
  | { rule: Condition };

export interface ExitGroup {
  any: ExitCondition[];
}

// --- position, sizing and costs ----------------------------------------------

export type MarginMode = 'isolated' | 'cross';

export interface PositionSettings {
  leverage: number;
  margin_mode: MarginMode;
}

export type Sizing =
  | { type: 'fixed_margin'; margin: number }
  | { type: 'fixed_notional'; notional: number }
  | { type: 'percent_of_equity'; percent: number }
  | { type: 'risk_per_trade'; percent: number };

export type Fees = 'venue_default' | { maker_bps: number; taker_bps: number };

/**
 * How funding is treated. `'ignore'` is a real option but a loud one: any
 * result produced with it overstates the return of a held position.
 */
export type FundingTreatment = 'actual' | { fixed_rate_per_interval: number } | 'ignore';

export interface Costs {
  fees: Fees;
  /** Basis points of adverse price movement assumed on every fill. */
  slippage_bps: number;
  funding: FundingTreatment;
}

// --- assumptions -------------------------------------------------------------

/**
 * A gap the assistant filled on the trader's behalf. Rendered in amber on the
 * read-back card. No run may start while any assumption is unconfirmed.
 */
export interface Assumption {
  /** Dotted path into the spec, e.g. `entry.all[1].right`. */
  field: string;
  text: string;
  confirmed: boolean;
}

// --- the spec ----------------------------------------------------------------

export interface StrategySpec {
  name: string;
  version: number;
  venue: Venue;
  universe: Universe;
  timeframe: Timeframe;
  direction: Direction;
  entry: ConditionGroup;
  exit: ExitGroup;
  position: PositionSettings;
  sizing: Sizing;
  costs: Costs;
  assumptions?: Assumption[];
  notes?: string;
}

// --- helpers the card needs --------------------------------------------------

/** Assumptions the trader has not yet accepted or changed. */
export function unconfirmedAssumptions(spec: StrategySpec): Assumption[] {
  return (spec.assumptions ?? []).filter((a) => !a.confirmed);
}

/**
 * Whether a run may start. Mirrors the engine's own gate - the engine is still
 * the authority, this is for disabling the button before the round trip.
 */
export function isRunnable(spec: StrategySpec): boolean {
  return unconfirmedAssumptions(spec).length === 0;
}

/**
 * True when a run would charge no funding.
 *
 * The results card must carry a warning whenever this holds: on a perp, a
 * strategy that holds positions and ignores funding is not a cheaper version of
 * the truth, it is a different and more flattering one.
 */
export function ignoresFunding(spec: StrategySpec): boolean {
  return spec.costs.funding === 'ignore';
}
