/**
 * One shared state layer, so every screen in this module says the same words.
 *
 * Spec 04's last section. The thresholds are rule 11's: a price older than 30
 * seconds blocks a new entry, and **nothing** blocks a cancel, a stop edit or a
 * reduce-only close, because those all reduce risk. That asymmetry is the whole
 * reason this is one function rather than a condition written out five times.
 */

export type MarketLevel =
  | 'normal'
  | 'stale'
  | 'paused'
  | 'unreachable'
  | 'backup'
  | 'shut'
  | 'limit_hit'
  | 'expired'
  | 'repriced';

export interface MarketStateInput {
  /** Age of the newest price, in milliseconds. */
  priceAgeMs: number;
  marketOpen: boolean;
  shutNote?: string;
  feed?: 'primary' | 'backup';
  /** K1 or K2 blocked trading for the rest of the trading day. */
  limitHit?: string;
  /** Seconds left on the open card; 0 or less means it has expired. */
  cardSecondsLeft?: number;
  /** The price has moved over half the stop distance since the card was built. */
  repriced?: boolean;
}

export interface MarketState {
  level: MarketLevel;
  /** The one sentence a screen shows beside the price. */
  note?: string;
  /** New entries are refused. Closing and stop edits are not. */
  newEntriesBlocked: boolean;
  /** Always true: closing reduces risk, so it is never blocked. */
  closingAllowed: true;
  /** Figures are shown greyed while this is true. */
  figuresStale: boolean;
}

const STALE_MS = 10_000;
const PAUSED_MS = 30_000;
const UNREACHABLE_MS = 60_000;

function seconds(ms: number): number {
  return Math.floor(ms / 1000);
}

/**
 * Worst state first, because a screen shows one sentence and it has to be the
 * one that matters: a hit limit outranks a shut market, which outranks a
 * paused feed, which outranks an expired card.
 */
export function marketState(input: MarketStateInput): MarketState {
  const base = { closingAllowed: true as const };

  if (input.limitHit !== undefined) {
    return {
      ...base,
      level: 'limit_hit',
      note: `${input.limitHit} New trades resume at 05:30 IST.`,
      newEntriesBlocked: true,
      figuresStale: false,
    };
  }

  if (input.priceAgeMs > UNREACHABLE_MS) {
    return {
      ...base,
      level: 'unreachable',
      note: 'Prices paused. Your stops are still in place.',
      newEntriesBlocked: true,
      figuresStale: true,
    };
  }

  if (input.priceAgeMs > PAUSED_MS) {
    return {
      ...base,
      level: 'paused',
      note: 'Prices paused. Your stops are still in place.',
      newEntriesBlocked: true,
      figuresStale: true,
    };
  }

  if (!input.marketOpen) {
    return {
      ...base,
      level: 'shut',
      note: input.shutNote ?? 'This market is shut. Price can jump at the next open.',
      newEntriesBlocked: true,
      figuresStale: false,
    };
  }

  if (input.feed === 'backup') {
    return {
      ...base,
      level: 'backup',
      note: 'Backup prices. Trading paused.',
      newEntriesBlocked: true,
      figuresStale: false,
    };
  }

  if (input.cardSecondsLeft !== undefined && input.cardSecondsLeft <= 0) {
    return {
      ...base,
      level: 'expired',
      note: 'This card expired. Build a new one.',
      newEntriesBlocked: true,
      figuresStale: false,
    };
  }

  if (input.repriced === true) {
    return {
      ...base,
      level: 'repriced',
      note: 'Price moved. New card ready.',
      newEntriesBlocked: false,
      figuresStale: false,
    };
  }

  if (input.priceAgeMs > STALE_MS) {
    return {
      ...base,
      level: 'stale',
      note: `Price ${seconds(input.priceAgeMs)} s old`,
      newEntriesBlocked: false,
      figuresStale: true,
    };
  }

  return { ...base, level: 'normal', newEntriesBlocked: false, figuresStale: false };
}

export { STALE_MS, PAUSED_MS, UNREACHABLE_MS };
