/**
 * Decimal-string helpers for **prices**, not rupees. Server only.
 *
 * Used for two small things the api has no endpoint for: where a Buy or Sell
 * draws the entry, stop and target lines (a day's typical move away), and the
 * 24-hour move. Neither is a figure the trader acts on without the engine
 * checking it: the card that follows is built, sized and risk-checked by the
 * api. Every value is a bigint scaled by 1e-8, so no float is involved. The one
 * rupee figure that passes through is a price he typed in rupees, turned into
 * dollars by `rupeesToPrice` at the api's own rate.
 */

const SCALE_DIGITS = 8;
const SCALE = 10n ** BigInt(SCALE_DIGITS);

export function scalePrice(text: string): bigint | null {
  const match = /^(\d+)(?:\.(\d+))?$/.exec(text.trim());
  if (match === null) return null;
  const fraction = (match[2] ?? '').padEnd(SCALE_DIGITS, '0').slice(0, SCALE_DIGITS);
  return BigInt(match[1]) * SCALE + BigInt(fraction === '' ? '0' : fraction);
}

export function unscalePrice(scaled: bigint): string {
  const negative = scaled < 0n;
  const magnitude = negative ? -scaled : scaled;
  const whole = magnitude / SCALE;
  const rest = (magnitude % SCALE).toString().padStart(SCALE_DIGITS, '0').replace(/0+$/, '');
  const body = rest === '' ? `${whole}` : `${whole}.${rest}`;
  return negative ? `-${body}` : body;
}

/** Snap to the tick, half away from zero. */
export function snapToTick(scaled: bigint, tick: bigint): bigint {
  if (tick <= 0n) return scaled;
  const steps = (scaled + tick / 2n) / tick;
  return steps * tick;
}

function abs(value: bigint): bigint {
  return value < 0n ? -value : value;
}

export interface Bar {
  high: bigint;
  low: bigint;
  close: bigint;
}

/** Average true range over the last `length` bars; null with too little history. */
export function averageTrueRange(bars: readonly Bar[], length = 14): bigint | null {
  if (bars.length < length + 1) return null;
  const recent = bars.slice(-(length + 1));
  let total = 0n;
  for (let i = 1; i < recent.length; i += 1) {
    const bar = recent[i];
    const previousClose = recent[i - 1].close;
    const a = bar.high - bar.low;
    const b = abs(bar.high - previousClose);
    const c = abs(bar.low - previousClose);
    total += a > b ? (a > c ? a : c) : b > c ? b : c;
  }
  return total / BigInt(length);
}

/** `(now - then) / then` in basis points, truncated toward zero. */
export function moveBps(then: bigint, now: bigint): number | null {
  if (then <= 0n) return null;
  return Number(((now - then) * 10_000n) / then);
}

/** `a / b` rounded half away from zero; `b` must be positive. */
export function roundDiv(a: bigint, b: bigint): bigint {
  const magnitude = ((a < 0n ? -a : a) * 2n + b) / (b * 2n);
  return a < 0n ? -magnitude : magnitude;
}

/**
 * A price typed in rupees per unit, as the dollar price the engine takes.
 *
 * Rule 1 puts rupees first on the ticket, and the browser may not work money
 * out, so the conversion lives here, on the server: at the api's own rate (its
 * mark in paise over its mark in dollars), snapped to the tick, half away from
 * zero. The engine re-sizes from whatever stop it receives, so the rupees he
 * accepts losing are unchanged by the snap. Null without a usable rate.
 */
export function rupeesToPrice(
  paise: bigint,
  mark: string,
  markPaise: string,
  tick: string,
): string | null {
  const markScaled = scalePrice(mark);
  const tickScaled = scalePrice(tick);
  if (markScaled === null || tickScaled === null || !/^\d+$/.test(markPaise)) return null;
  const rate = BigInt(markPaise);
  if (paise <= 0n || rate <= 0n || markScaled <= 0n) return null;
  // paise × (dollars per paise), rounded half up, on the 1e-8 scale.
  const scaled = (paise * markScaled * 2n + rate) / (rate * 2n);
  const snapped = snapToTick(scaled, tickScaled);
  return snapped <= 0n ? null : unscalePrice(snapped);
}

/**
 * A dollar price as rupees a unit, in integer paise, at the api's own rate
 * (its mark in paise over its mark in dollars). Half away from zero.
 *
 * The inverse of `rupeesToPrice`, and the one place that rate is applied in
 * this direction: the normal-daily-move figure, the chart's rupee price scale
 * and the average a fill is shown at all come through here, so no two screens
 * can disagree about what a dollar price is worth. Pure and bigint-only, so the
 * chart (a client component) may import it for axis labels; every figure the
 * trader acts on still comes from the engine's card. Null without a usable rate
 * or for a price that is not a plain decimal.
 */
export function priceToPaise(price: string, mark: string, markPaise: string): string | null {
  const priceScaled = scalePrice(price);
  const markScaled = scalePrice(mark);
  if (priceScaled === null || markScaled === null || !/^\d+$/.test(markPaise)) return null;
  const rate = BigInt(markPaise);
  if (rate <= 0n || markScaled <= 0n) return null;
  return roundDiv(priceScaled * rate, markScaled).toString();
}

/** A round-rupee label for the chart's price scale, and where it sits in dollars. */
export interface RupeeTick {
  /** The dollar price the label sits at, snapped to the tick (for placing it). */
  price: string;
  /** The rupees a unit the label says, integer paise. */
  paise: string;
  /** 0 is the coarsest set of steps; a screen shows one set, a finer one as it zooms in. */
  level: number;
}

function niceStep(range: bigint, count: number): bigint {
  const raw = range / BigInt(count);
  if (raw <= 1n) return 1n;
  let magnitude = 1n;
  while (magnitude * 10n <= raw) magnitude *= 10n;
  for (const mantissa of [1n, 2n, 5n, 10n]) {
    if (mantissa * magnitude >= raw) return mantissa * magnitude;
  }
  return 10n * magnitude;
}

/** The next smaller step in the 1-2-5 sequence: 5 -> 2 -> 1 -> 0.5 -> 0.2 -> 0.1. */
function smaller(step: bigint): bigint {
  let magnitude = 1n;
  while (magnitude * 10n <= step) magnitude *= 10n;
  const lead = step / magnitude;
  if (lead >= 5n) return 2n * magnitude;
  if (lead >= 2n) return magnitude;
  return magnitude >= 10n ? (5n * magnitude) / 10n : step;
}

/**
 * Round-rupee ticks for the chart's price scale (rule 1), between two dollar
 * prices, at six levels of detail (each level is its own set of round steps).
 *
 * The scale is in rupees a unit, so the labels are round rupee figures (every
 * ₹2,000, say) and each is placed at the dollar price the api's rate gives it,
 * through `rupeesToPrice`, the same conversion the ticket's typed prices use.
 * The browser only draws them where they were put; it works nothing out.
 */
export function rupeeTicks(
  low: string,
  high: string,
  mark: string,
  markPaise: string,
  tick: string,
): RupeeTick[] {
  const lowPaise = priceToPaise(low, mark, markPaise);
  const highPaise = priceToPaise(high, mark, markPaise);
  if (lowPaise === null || highPaise === null) return [];
  const from = BigInt(lowPaise);
  const to = BigInt(highPaise);
  if (to <= from) return [];
  const range = to - from;
  const coarse = niceStep(range, 5);
  // Six sets, each its own round step, so a screen zoomed into a small part of a
  // long history still finds one with a handful of labels in view. A screen shows
  // one set at a time (the finest that fits), never a mix of steps.
  const steps = [coarse];
  for (let i = 0; i < 5; i += 1) steps.push(smaller(steps[steps.length - 1]));
  const out: RupeeTick[] = [];
  steps.forEach((step, level) => {
    let at = ((from + step - 1n) / step) * step;
    for (let count = 0; at <= to && count < 600; count += 1, at += step) {
      const key = at.toString();
      const price = rupeesToPrice(at, mark, markPaise, tick);
      if (price === null) continue;
      out.push({ price, paise: key, level });
    }
  });
  return out;
}
