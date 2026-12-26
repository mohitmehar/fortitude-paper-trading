/**
 * Money, for display.
 *
 * **This module formats; it does not calculate.** Every figure a trader acts
 * on — realised PnL, fees, funding, margin, the liquidation price — is
 * computed in the Python engine with exact decimals and arrives here as a
 * decimal string. The browser's job is to render it.
 *
 * That split is deliberate. Perp notionals routinely exceed what a JavaScript
 * number can hold exactly once you scale to the eight decimal places crypto
 * needs: 2^53 runs out around 9e15, and a single multiplication of a scaled
 * price by a scaled quantity passes it. Rather than build a big-integer layer
 * in two languages and keep them agreeing, the engine owns the ledger.
 *
 * Numbers that are only ever looked at — a percentage on a card, a chart axis —
 * are fine as JavaScript numbers and are marked as indicative where it matters.
 */

import { CURRENCY_DECIMALS, type Currency } from './types';

/** Currencies written with Indian lakh/crore digit grouping. */
const INDIAN_GROUPED: ReadonlySet<Currency> = new Set<Currency>(['INR']);

const SYMBOLS: Partial<Record<Currency, string>> = {
  INR: '₹',
  USDT: '$',
  USDC: '$',
};

function localeFor(currency: Currency): string {
  return INDIAN_GROUPED.has(currency) ? 'en-IN' : 'en-US';
}

/**
 * Parse a decimal string for display only.
 *
 * Returns NaN rather than throwing: a malformed figure should render as a dash
 * on one card, not take down the screen around it.
 */
function toNumber(value: string | number): number {
  if (typeof value === 'number') return value;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : Number.NaN;
}

/**
 * "1,234.56 USDT" / "₹1,23,456.78"
 *
 * Crypto amounts keep the ticker, because "$" on a USDT figure invites someone
 * to read it as dollars when the two can differ.
 */
export function formatMoney(
  value: string | number,
  currency: Currency,
  options: { decimals?: number; showTicker?: boolean } = {},
): string {
  const amount = toNumber(value);
  if (Number.isNaN(amount)) return '—';

  const decimals = options.decimals ?? CURRENCY_DECIMALS[currency];
  const body = new Intl.NumberFormat(localeFor(currency), {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  }).format(amount);

  if (currency === 'INR') return `${SYMBOLS.INR}${body}`;

  const showTicker = options.showTicker ?? true;
  return showTicker ? `${body} ${currency}` : body;
}

/** Always signed, for anything representing a gain or a loss. */
export function formatSignedMoney(
  value: string | number,
  currency: Currency,
  options: { decimals?: number } = {},
): string {
  const amount = toNumber(value);
  if (Number.isNaN(amount)) return '—';
  const sign = amount > 0 ? '+' : '';
  return `${sign}${formatMoney(amount, currency, options)}`;
}

const CRORE = 10_000_000;
const LAKH = 100_000;

/**
 * Large figures the way the reader counts them: lakh and crore for rupees,
 * K/M/B for everything else. Used for notional, open interest and volume.
 */
export function formatCompact(value: string | number, currency: Currency): string {
  const amount = toNumber(value);
  if (Number.isNaN(amount)) return '—';

  const abs = Math.abs(amount);
  const sign = amount < 0 ? '-' : '';

  if (INDIAN_GROUPED.has(currency)) {
    const symbol = SYMBOLS.INR;
    if (abs >= CRORE) return `${sign}${symbol}${(abs / CRORE).toFixed(2)} Cr`;
    if (abs >= LAKH) return `${sign}${symbol}${(abs / LAKH).toFixed(2)} L`;
    if (abs >= 1_000) return `${sign}${symbol}${(abs / 1_000).toFixed(2)} K`;
    return `${sign}${symbol}${abs.toFixed(2)}`;
  }

  const suffix = abs >= 1e9 ? 'B' : abs >= 1e6 ? 'M' : abs >= 1e3 ? 'K' : '';
  const divisor = abs >= 1e9 ? 1e9 : abs >= 1e6 ? 1e6 : abs >= 1e3 ? 1e3 : 1;
  return `${sign}${(abs / divisor).toFixed(2)}${suffix} ${currency}`;
}

/**
 * A price at the contract's own precision.
 *
 * Perp tick sizes vary enormously — 0.1 on BTC, 0.00001 on a small-cap alt —
 * so rendering everything to two decimals would hide the only digits that move.
 */
export function formatPrice(value: string | number, tickSize: string): string {
  const amount = toNumber(value);
  if (Number.isNaN(amount)) return '—';

  const decimals = decimalsOf(tickSize);
  return new Intl.NumberFormat('en-US', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  }).format(amount);
}

/** A quantity at the contract's step size. */
export function formatQuantity(value: string | number, stepSize: string): string {
  const amount = toNumber(value);
  if (Number.isNaN(amount)) return '—';
  const decimals = decimalsOf(stepSize);
  return amount.toFixed(decimals);
}

/** Decimal places implied by an increment like "0.001" (three). */
export function decimalsOf(increment: string): number {
  const dot = increment.indexOf('.');
  if (dot === -1) return 0;
  return increment.length - dot - 1 - trailingZeros(increment);
}

function trailingZeros(value: string): number {
  let count = 0;
  for (let i = value.length - 1; i >= 0 && value[i] === '0'; i -= 1) count += 1;
  return count;
}

/** "+1.24%" / "-0.37%" — signed, because direction is the point. */
export function formatPercent(fraction: number, digits = 2): string {
  if (!Number.isFinite(fraction)) return '—';
  const pct = fraction * 100;
  const sign = pct > 0 ? '+' : '';
  return `${sign}${pct.toFixed(digits)}%`;
}

/**
 * A funding rate, which is a tiny number per interval and needs more decimals
 * than a price change: 0.0001 is a perfectly ordinary rate and would round to
 * "+0.00%" at two.
 */
export function formatFundingRate(fraction: number): string {
  if (!Number.isFinite(fraction)) return '—';
  const sign = fraction > 0 ? '+' : '';
  return `${sign}${(fraction * 100).toFixed(4)}%`;
}

/** "10x" — leverage, as traders write it. */
export function formatLeverage(leverage: number): string {
  if (!Number.isFinite(leverage) || leverage <= 0) return '—';
  return Number.isInteger(leverage) ? `${leverage}x` : `${leverage.toFixed(1)}x`;
}
