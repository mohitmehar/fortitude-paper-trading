/**
 * The arithmetic behind the leverage ladder. Integer paise throughout; no float
 * touches a rupee figure (R10).
 *
 *   cover    = availableMarginPaise()   (equity - in use - D2's 20% reserve)
 *   notional = cover x leverage
 *   stop%    = rupee risk / notional
 *   good day = notional x 0.85%
 *
 * Rounding: the stop distance rounds DOWN to a hundredth of a percent, which is
 * the cautious side - a tighter stop is reached more often, so the count asked
 * for it can only be the same or higher than the truth - and the position the
 * engine sizes from it can only be the same or smaller. The good-day figure
 * rounds DOWN (a gain). "Most you can lose" is the risk the trader set, shown
 * rounded UP to the rupee by `MoneyText`.
 */

/** D2 check 4: the share of EQUITY that stays free, in percent. */
export const SPARE_PERCENT = 20n;

/** Ceiling division, so a reserve is never rounded in the trader's favour. */
function ceilDiv(numerator: bigint, denominator: bigint): bigint {
  return (numerator + denominator - 1n) / denominator;
}

/**
 * The money available to put behind a new position: equity, less the margin
 * other trades already hold, less D2's walled-off 20% reserve.
 *
 * **This is the one rule, and it is the point of this function existing.** The
 * ladder used to take 80% of the free balance while the engine's cross backing
 * took equity minus margin-in-use minus the reserve. On a ₹25,000 account with
 * ₹4,000 in use that is ₹16,800 against ₹16,000 - close enough to look like a
 * rounding difference and far enough to be two different promises about the
 * same money. The owner's decision of 13 Nov 2026 is one rule everywhere, and
 * this is it; `cross_backing_paise` in the engine is the authority it mirrors.
 *
 * Note what this is NOT. It is the margin ALLOCATED to the position, which sets
 * the size and therefore the stop distance. It is the same number in both
 * margin modes, which is what keeps the toggle's central claim true: the stop,
 * the rupees at risk and the odds of being stopped do not move when the mode
 * does. Only what BACKS the position against a forced close changes, and that
 * is a separate question answered in the engine.
 */
export function availableMarginPaise(equityPaise: bigint, inUsePaise: bigint): bigint {
  if (equityPaise <= 0n) return 0n;
  const reserve = ceilDiv(equityPaise * SPARE_PERCENT, 100n);
  const free = equityPaise - inUsePaise - reserve;
  return free > 0n ? free : 0n;
}

/**
 * Assumption (the owner's design, not a measured figure): the "good day" is a
 * day that moves 0.85% the trader's way. Expressed in hundredths of a percent.
 */
export const GOOD_DAY_HUNDREDTHS = 85n;

/** The look-back the red bar counts over. */
export const ODDS_WINDOW_DAYS = 90;

/**
 * 80% of a budget, rounded down.
 *
 * @deprecated Superseded by {@link availableMarginPaise}, which is the single
 * rule the engine also uses. Kept only so an older caller fails loudly at review
 * rather than silently producing the other number; delete it once nothing
 * imports it.
 */
export function coverPaise(budgetPaise: bigint): bigint {
  return (budgetPaise * (100n - SPARE_PERCENT)) / 100n;
}

export interface LadderFigures {
  level: number;
  notionalPaise: bigint;
  /** The stop distance in hundredths of a percent, rounded down. 50 = 0.50%. */
  stopHundredths: bigint;
  /** "0.50", ready to print or send. */
  stopPctText: string;
  /** What a day moving `GOOD_DAY_HUNDREDTHS` the trader's way pays, rounded down. */
  goodDayPaise: bigint;
}

/** 125n -> "1.25". */
export function hundredthsToText(hundredths: bigint): string {
  const whole = hundredths / 100n;
  const rest = (hundredths % 100n).toString().padStart(2, '0');
  return `${whole}.${rest}`;
}

/**
 * The figures for one level, or null when they cannot be shown honestly: no
 * cover, no risk, a level under 1x, or a stop so close it rounds to 0.00%.
 */
export function ladderFigures(
  coverPaise: bigint,
  riskPaise: bigint,
  level: number,
): LadderFigures | null {
  if (!Number.isInteger(level) || level < 1) return null;
  if (coverPaise <= 0n || riskPaise <= 0n) return null;
  const notionalPaise = coverPaise * BigInt(level);
  if (notionalPaise <= 0n) return null;
  const stopHundredths = (riskPaise * 10_000n) / notionalPaise;
  if (stopHundredths <= 0n) return null;
  return {
    level,
    notionalPaise,
    stopHundredths,
    stopPctText: hundredthsToText(stopHundredths),
    goodDayPaise: (notionalPaise * GOOD_DAY_HUNDREDTHS) / 10_000n,
  };
}
