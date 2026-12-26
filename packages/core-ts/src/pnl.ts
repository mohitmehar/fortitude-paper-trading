/**
 * Position maths for linear perpetuals — **indicative, for the screen**.
 *
 * These let the browser tick a PnL figure and draw a liquidation line between
 * engine updates. The engine's numbers are authoritative; where the two
 * disagree, the engine wins and the screen is the thing that is wrong.
 *
 * Everything here assumes a **LINEAR** contract (margined in the quote
 * currency). Inverse contracts invert the PnL curve and every formula below
 * changes; the spec validator rejects them rather than letting these run.
 *
 * Fees and accrued funding are left out of the liquidation estimate, which
 * makes it slightly optimistic — a real liquidation arrives a little earlier
 * than this says. Call it a guide rail, not a guarantee, and never size a
 * position from it.
 */

import type { PerpPosition, Side } from './types';

export interface PositionInputs {
  side: Side;
  /** Position size in base units, positive. */
  quantity: number;
  entryPrice: number;
  leverage: number;
  /** Maintenance margin rate as a fraction, e.g. 0.005 for 0.5%. */
  maintenanceMarginRate: number;
}

function check(inputs: PositionInputs): void {
  const { quantity, entryPrice, leverage, maintenanceMarginRate } = inputs;
  if (!(quantity > 0)) throw new Error('quantity must be positive; side carries direction');
  if (!(entryPrice > 0)) throw new Error('entryPrice must be positive');
  if (!(leverage > 0)) throw new Error('leverage must be positive');
  if (maintenanceMarginRate < 0 || maintenanceMarginRate >= 1) {
    throw new Error('maintenanceMarginRate must be a fraction between 0 and 1');
  }
  if (leverage > 1 / maintenanceMarginRate && maintenanceMarginRate > 0) {
    throw new Error(
      `Leverage ${leverage}x exceeds what a ${maintenanceMarginRate * 100}% maintenance ` +
        'margin can support: the position would open already liquidatable.',
    );
  }
}

/** Position value at a price, in the quote currency. */
export function notional(quantity: number, price: number): number {
  return quantity * price;
}

/** Margin required to open, in the quote currency. */
export function initialMargin(inputs: PositionInputs): number {
  check(inputs);
  return notional(inputs.quantity, inputs.entryPrice) / inputs.leverage;
}

/**
 * Open profit or loss at a mark price.
 *
 * Assessed on the **mark** price, not the last traded price: venues mark and
 * liquidate on their own index, and during a wick the two can differ enough to
 * matter.
 */
export function unrealisedPnl(inputs: PositionInputs, markPrice: number): number {
  check(inputs);
  const move = markPrice - inputs.entryPrice;
  return inputs.side === 'LONG' ? inputs.quantity * move : -inputs.quantity * move;
}

/** Return on the margin committed, as a fraction. Leverage multiplies this. */
export function returnOnEquity(inputs: PositionInputs, markPrice: number): number {
  const margin = initialMargin(inputs);
  if (margin === 0) return 0;
  return unrealisedPnl(inputs, markPrice) / margin;
}

/**
 * The price at which the venue would close the position.
 *
 * Liquidation happens when the remaining margin no longer covers the
 * maintenance requirement:
 *
 *     margin + unrealisedPnl = maintenanceMarginRate x quantity x price
 *
 * Solving for price, with margin = quantity x entry / leverage:
 *
 *     long:  entry x (1 - 1/leverage) / (1 - mmr)
 *     short: entry x (1 + 1/leverage) / (1 + mmr)
 *
 * A long at 10x with a 0.5% maintenance rate liquidates about 9.5% below
 * entry — which is the whole risk of the instrument in one number, and why it
 * belongs on the read-back card before anything runs.
 */
export function liquidationPrice(inputs: PositionInputs): number {
  check(inputs);
  const { side, entryPrice, leverage, maintenanceMarginRate: mmr } = inputs;

  return side === 'LONG'
    ? (entryPrice * (1 - 1 / leverage)) / (1 - mmr)
    : (entryPrice * (1 + 1 / leverage)) / (1 + mmr);
}

/** How far the price can move against the position, as a fraction of entry. */
export function distanceToLiquidation(inputs: PositionInputs): number {
  const liq = liquidationPrice(inputs);
  return Math.abs(liq - inputs.entryPrice) / inputs.entryPrice;
}

/**
 * Funding owed over a number of settlements, at a flat rate.
 *
 * Positive means the trader pays. Real funding varies every interval, so this
 * is a projection for a card, never a backtest input — a backtest walks the
 * venue's actual rate history.
 */
export function projectedFunding(
  inputs: PositionInputs,
  ratePerInterval: number,
  settlements: number,
): number {
  check(inputs);
  if (settlements < 0) throw new Error('settlements cannot be negative');

  const value = notional(inputs.quantity, inputs.entryPrice);
  const paidByLong = value * ratePerInterval * settlements;
  return inputs.side === 'LONG' ? paidByLong : -paidByLong;
}

/** Fractional change between two prices, or null when there is no base. */
export function percentChange(current: number, previous: number): number | null {
  if (previous === 0 || !Number.isFinite(previous) || !Number.isFinite(current)) {
    return null;
  }
  return (current - previous) / Math.abs(previous);
}

/** Read a stored position into the shape these functions take. */
export function inputsFrom(position: PerpPosition, maintenanceMarginRate: number): PositionInputs {
  return {
    side: position.side,
    quantity: Number(position.quantity),
    entryPrice: Number(position.entryPrice),
    leverage: position.leverage,
    maintenanceMarginRate,
  };
}
