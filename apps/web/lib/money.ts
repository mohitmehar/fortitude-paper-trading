/**
 * Rupees, for the screen.
 *
 * Rupee amounts cross the wire as an **integer number of paise** (R10), because
 * that is the only representation that survives arithmetic intact. This module
 * turns paise into something a trader reads - "₹1,23,456" - and does no
 * arithmetic on money beyond dividing by 100 for display.
 *
 * Every figure here is a *preview*. The server recomputes anything that is sent
 * anywhere, so if this and the engine ever disagree, the engine is right and the
 * screen is the thing that is wrong.
 *
 * Why `bigint` is accepted: ₹92,23,37,20,368 is where a JavaScript number stops
 * being exact. Account sizes will not reach that, but a notional at leverage
 * times a scaled price can, and a silent rounding in a money figure is the one
 * bug this file exists to prevent. JSON carries paise as a string or a number;
 * both are accepted, and a string is parsed as an integer, never as a float.
 */

const PAISE_PER_RUPEE = 100n;
const RUPEE = '₹';

/** A true minus (U+2212), as the design draws it, not a hyphen. */
const MINUS = '−';

/**
 * en-IN gives lakh/crore grouping: 1,23,456 rather than 123,456.
 *
 * Decimal style rather than currency style, and the symbol is prepended by
 * hand, so that the *rupee* part can be passed as a `bigint` - which `Intl`
 * formats exactly, however large - and the paise appended as two literal
 * digits. Converting to a number first is what would lose precision, and that
 * is the one thing a money formatter must not do.
 */
const GROUPED = new Intl.NumberFormat('en-IN', {
  style: 'decimal',
  useGrouping: true,
  maximumFractionDigits: 0,
});

/**
 * Accept what the api might send and get to an exact integer.
 *
 * Returns null rather than throwing: a malformed figure should render as a dash
 * on one card, not take down the screen around it.
 */
export function toPaise(value: bigint | number | string): bigint | null {
  if (typeof value === 'bigint') return value;

  if (typeof value === 'number') {
    return Number.isInteger(value) ? BigInt(value) : null;
  }

  const text = value.trim();
  if (!/^-?\d+$/.test(text)) return null;
  return BigInt(text);
}

export interface FormatPaiseOptions {
  /** Drop the paise part. Use for figures a trader reads at a glance. */
  whole?: boolean;
  /** Prefix a non-negative figure with "+". Use for a P&L column. */
  signed?: boolean;
}

/** "₹1,23,456" from an exact rupee count, however large. */
function rupeeString(rupees: bigint): string {
  return `${RUPEE}${GROUPED.format(rupees)}`;
}

/** Round a non-negative paise count to the nearest rupee, half away from zero. */
function roundToRupee(magnitude: bigint): bigint {
  return (magnitude + PAISE_PER_RUPEE / 2n) / PAISE_PER_RUPEE;
}

/**
 * "₹1,23,456.78" — the only way a rupee figure reaches a screen.
 *
 * Every step is integer arithmetic on bigints, so the figure on screen is the
 * figure the engine sent, whatever its size.
 */
export function formatPaise(
  value: bigint | number | string,
  options: FormatPaiseOptions = {},
): string {
  const paise = toPaise(value);
  if (paise === null) return '—';

  const negative = paise < 0n;
  const magnitude = negative ? -paise : paise;

  // The sign follows the rounding: a figure that shows as zero is "₹0".
  let body: string;
  let showsZero: boolean;
  if (options.whole) {
    const rupees = roundToRupee(magnitude);
    body = rupeeString(rupees);
    showsZero = rupees === 0n;
  } else {
    const rupees = magnitude / PAISE_PER_RUPEE;
    const remainder = magnitude % PAISE_PER_RUPEE;
    body = `${rupeeString(rupees)}.${remainder.toString().padStart(2, '0')}`;
    showsZero = magnitude === 0n;
  }

  if (showsZero) return body;
  if (negative) return `${MINUS}${body}`;
  return options.signed ? `+${body}` : body;
}

/**
 * "most you can lose" rounds **up** to the rupee (R10).
 *
 * A loss figure shown lower than the real one is the one rounding error that
 * can cost a trader money, so it always rounds against him - the magnitude goes
 * up whichever side of zero it is on.
 */
export function formatMaxLossPaise(value: bigint | number | string): string {
  const paise = toPaise(value);
  if (paise === null) return '—';

  const negative = paise < 0n;
  const magnitude = negative ? -paise : paise;

  const rupees = magnitude / PAISE_PER_RUPEE;
  const roundedUp = magnitude % PAISE_PER_RUPEE === 0n ? rupees : rupees + 1n;

  const body = rupeeString(roundedUp);
  return negative ? `${MINUS}${body}` : body;
}

export { formatPercent, formatPrice, formatLeverage, formatFundingRate } from '@fortitude/core';
