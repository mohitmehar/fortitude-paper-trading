/**
 * Core domain types.
 *
 * Kisa trades **perpetual futures** — crypto perps and perps on TradFi
 * underlyings (gold, oil, equity indices, FX) listed on the same venues.
 * A perp has no expiry; instead it is tethered to spot by a *funding* payment
 * exchanged between longs and shorts on a fixed clock.
 *
 * That single fact drives most of this file: positions carry leverage, margin
 * and a liquidation price, and holding one costs money every funding interval
 * whether or not the price moves.
 */

/**
 * Where a contract is listed.
 *
 * Which of these Kisa uses is still open; the adapter interface is written so
 * the choice is a configuration change, not a rewrite.
 */
export type Venue = 'OTHER' | 'DELTA' | 'MOCHA';

/** What the perp is written on. */
export type UnderlyingClass =
  | 'CRYPTO'
  /** Perps on non-crypto underlyings: gold, oil, equity indices, FX. */
  | 'COMMODITY'
  | 'INDEX'
  | 'FX';

/**
 * How a contract settles.
 *
 * - `LINEAR`: quoted and margined in the quote currency (BTCUSDT margined in
 *   USDT). PnL is linear in price. This is what the engine implements.
 * - `INVERSE`: margined in the base asset (BTCUSD margined in BTC). PnL is
 *   non-linear in price, so every formula differs. Deliberately **not**
 *   implemented — the spec validator rejects it rather than computing
 *   plausible-looking wrong numbers.
 */
export type SettlementStyle = 'LINEAR' | 'INVERSE';

/** Currencies the platform can quote, margin or settle in. */
export type Currency = 'USDT' | 'USDC' | 'INR' | 'BTC' | 'ETH';

/**
 * Decimal places each currency is counted in. Used only for display; the
 * engine holds exact decimals and is the authority on every figure.
 */
export const CURRENCY_DECIMALS: Record<Currency, number> = {
  USDT: 2,
  USDC: 2,
  INR: 2,
  BTC: 8,
  ETH: 6,
};

export interface PerpContract {
  /** Our own stable id. Venue ids change; ours does not. */
  id: string;
  venue: Venue;
  /** The venue's trading symbol, e.g. "BTCUSDT", "B-XAU_USDT". */
  symbol: string;
  /** Human name, e.g. "Bitcoin perpetual". */
  name: string;

  underlyingClass: UnderlyingClass;
  settlement: SettlementStyle;

  /** Asset being priced, e.g. "BTC", "XAU". */
  base: string;
  /** Currency the price is quoted in. */
  quote: Currency;
  /** Currency margin is posted in. For LINEAR contracts this equals `quote`. */
  marginAsset: Currency;

  /** Smallest valid price increment, as a decimal string, e.g. "0.5". */
  tickSize: string;
  /** Smallest valid quantity increment, as a decimal string, e.g. "0.001". */
  stepSize: string;
  /** Units of base asset per contract. 1 on venues that quote in base units. */
  contractSize: string;

  /** Highest leverage the venue allows on this contract. */
  maxLeverage: number;
  /**
   * Fraction of notional that must remain as margin before liquidation,
   * e.g. 0.005 for 0.5%. Venues tier this by position size; this is the base
   * tier, and the engine treats it as a floor rather than the whole truth.
   */
  maintenanceMarginRate: number;

  /** Hours between funding payments. Commonly 8; some venues use 1 or 4. */
  fundingIntervalHours: number;
  /**
   * Hours after UTC midnight at which the first funding of the day settles.
   * With an 8-hour interval and offset 0: 00:00, 08:00, 16:00 UTC.
   */
  fundingOffsetHours: number;

  isActive: boolean;
}

export type Side = 'LONG' | 'SHORT';

export type MarginMode = 'ISOLATED' | 'CROSS';

/**
 * A quote at a moment in time.
 *
 * Perps carry two prices that matter and are not the same number:
 * `lastPrice` is where the contract last traded, while `markPrice` is the
 * venue's reference — usually an index of spot venues plus a basis term.
 * **Liquidation and unrealised PnL are assessed on the mark price**, so using
 * last price for either would mis-state risk, sometimes badly during a wick.
 */
export interface PerpQuote {
  contractId: string;
  lastPrice: string;
  markPrice: string;
  indexPrice: string;
  /** Current funding rate for the next settlement, as a decimal fraction. */
  fundingRate: string;
  /** When the next funding settles. */
  nextFundingAt: Date;
  /** When the venue stamped this quote, not when we received it. */
  asOf: Date;
}

/**
 * An open position.
 *
 * Quantities and prices are decimal **strings**, not numbers. Binary floating
 * point cannot hold 0.1 exactly, and a perp position is marked, funded and
 * liquidated against exact decimals. The engine parses these into exact
 * decimals; the browser uses them for display.
 */
export interface PerpPosition {
  contractId: string;
  side: Side;
  /** Position size in base units, always positive; `side` carries direction. */
  quantity: string;
  entryPrice: string;
  leverage: number;
  marginMode: MarginMode;
  /** Margin committed to this position, in the contract's margin asset. */
  margin: string;
  /** Price at which the venue would close this position. */
  liquidationPrice: string;
  /** Funding paid (positive) or received (negative) so far, in margin asset. */
  fundingPaid: string;
  openedAt: Date;
}

/** One funding settlement against a position. */
export interface FundingPayment {
  contractId: string;
  settledAt: Date;
  /** Decimal fraction applied to notional, e.g. "0.0001" for 1 bp. */
  rate: string;
  /** Positive means the trader paid; negative means they received. */
  amount: string;
  currency: Currency;
}
