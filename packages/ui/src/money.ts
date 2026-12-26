/**
 * Rupees from integer paise, for the screen.
 *
 * R10: a rupee amount is an integer number of paise and is never a float. Every
 * step here is bigint arithmetic, and the only arithmetic is the division by 100
 * a display needs. These are previews; the server recomputes anything that is
 * sent anywhere.
 */

const PAISE_PER_RUPEE = 100n;

/** A true minus (U+2212), as the design draws it, not a hyphen. */
export const MINUS = '−';

/** en-IN gives lakh/crore grouping (1,23,456). `bigint` is formatted exactly. */
const GROUPED = new Intl.NumberFormat('en-IN', {
  style: 'decimal',
  useGrouping: true,
  maximumFractionDigits: 0,
});

export type PaiseInput = bigint | number | string;

/** How a whole-rupee figure rounds. Sizes down, "most you can lose" up. */
export type Rounding = 'nearest' | 'up' | 'down';

export interface FormatRupeesOptions {
  /** Drop the paise. Use for figures read at a glance. */
  whole?: boolean;
  /** Rounding for `whole`. Rounds the magnitude, so a loss of -1.5 up is -2. */
  round?: Rounding;
  /** Prefix a non-negative figure with "+". */
  signed?: boolean;
}

/** Exact integer from what the API might send, or null (never throws). */
export function toPaise(value: PaiseInput): bigint | null {
  if (typeof value === 'bigint') return value;
  if (typeof value === 'number') return Number.isInteger(value) ? BigInt(value) : null;
  const text = value.trim();
  return /^-?\d+$/.test(text) ? BigInt(text) : null;
}

function wholeRupees(magnitude: bigint, round: Rounding): bigint {
  const rupees = magnitude / PAISE_PER_RUPEE;
  const rest = magnitude % PAISE_PER_RUPEE;
  if (rest === 0n || round === 'down') return rupees;
  if (round === 'up') return rupees + 1n;
  return rest * 2n >= PAISE_PER_RUPEE ? rupees + 1n : rupees;
}

/** "₹1,23,456" or "₹1,23,456.78"; an em dash for a malformed figure. */
export function formatRupees(value: PaiseInput, options: FormatRupeesOptions = {}): string {
  const paise = toPaise(value);
  if (paise === null) return '—';

  const magnitude = paise < 0n ? -paise : paise;

  // The sign is decided after rounding: a figure that shows as zero is "₹0",
  // never "-₹0" and never "+₹0".
  let body: string;
  let showsZero: boolean;
  if (options.whole) {
    const rupees = wholeRupees(magnitude, options.round ?? 'nearest');
    body = `₹${GROUPED.format(rupees)}`;
    showsZero = rupees === 0n;
  } else {
    const rest = (magnitude % PAISE_PER_RUPEE).toString().padStart(2, '0');
    body = `₹${GROUPED.format(magnitude / PAISE_PER_RUPEE)}.${rest}`;
    showsZero = magnitude === 0n;
  }

  if (showsZero) return body;
  if (paise < 0n) return `${MINUS}${body}`;
  return options.signed ? `+${body}` : body;
}

/**
 * The "Cost to hold" sentence (spec 04, T1). Under Rs 1: "Less than ₹1 a day".
 * Negative funding pays the trader. Input is paise per day, from the server.
 */
export function describeCostToHold(paisePerDay: PaiseInput): string {
  const paise = toPaise(paisePerDay);
  if (paise === null) return '—';
  const magnitude = paise < 0n ? -paise : paise;
  if (magnitude < PAISE_PER_RUPEE) return 'Less than ₹1 a day';
  const amount = formatRupees(magnitude, { whole: true });
  return paise < 0n ? `Pays you about ${amount} a day` : `About ${amount} a day`;
}
