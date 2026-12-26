/**
 * AI nudges against costly habits (T12). **Server only.**
 *
 * Who does what, and why it is split this way:
 *
 * - **Code decides.** `matchPatterns` looks at the draft and his own history
 *   and returns the patterns that matched. The model is not consulted and
 *   cannot add one (rule 3).
 * - **Code supplies every number.** `costFor` counts his tagged trades against
 *   his others and returns integer paise and plain counts.
 * - **The model only words the sentence**, through `wordNudge`. There is no
 *   model key in this environment (Q13), so it fails closed and the fixed
 *   wording is used. The same path runs when the reply is slow, fails its
 *   `{sentence}` schema, or contains a number code did not supply.
 * - **No nudge names a direction or a price.** `namesADirection` checks every
 *   sentence, AI or fixed, against the one list in `@fortitude/ui`.
 *
 * Nothing here blocks: the three actions are soft and the hard limits are the
 * risk engine's. At most two nudges per card, the costliest first.
 */

import type { NudgeCostPart, NudgePattern, NudgeWire, Side } from '../contracts';
import {
  comparisonTrades,
  OWNER_USER_ID,
  patternTrades,
  tradesFor,
  type TradeRecord,
} from './history';
import { hoursToNextEvent } from './calendar';

/** Spec 04: below this, the fixed line shows with no cost beside it. */
const MINIMUM_PATTERN_TRADES = 5;
/** Spec 04 (Assumption): the comparison group needs as many. */
const MINIMUM_COMPARISON_TRADES = 5;
/** Spec 04 (Assumption): at most two nudges, highest cost first. */
const MAX_NUDGES = 2;

export const FIXED_WORDING: Record<NudgePattern, string> = {
  revenge_trade: 'You opened this soon after a stop-out on the same instrument.',
  sizing_up_after_a_loss: 'This risks more than your usual amount, straight after a loss.',
  widening_the_stop: 'You are moving your stop further from the price.',
  averaging_down: 'You are adding to a trade that is losing.',
  overtrading: 'This is more trades than you usually make in a day.',
  chasing_a_move: 'The price has already moved far more than usual today before this entry.',
  trading_into_an_event: 'A scheduled event is due within the half hour.',
  late_night: 'This is outside your usual trading hours.',
};

/** Quiet hours (Assumption): 23:00 to 07:00 IST, from his settings. */
export const QUIET_HOURS = { from: 23, to: 7 } as const;

// ---------------------------------------------------------------------------
// What code looks at
// ---------------------------------------------------------------------------

export interface NudgeContext {
  userId: string;
  instrument: string;
  side: Side;
  /** What this card risks, in paise. */
  riskPaise: bigint;
  /** Where the card came from. A mandate already covers the other two. */
  source: 'manual' | 'chart' | 'strategy' | 'agent';
  /** Minutes since his last stop-out on this instrument; null if none today. */
  minutesSinceStopOutHere: number | null;
  /** Did his last closed trade lose? */
  lastTradeLost: boolean;
  /** He is dragging an open stop further from the price. */
  wideningOpenStop: boolean;
  /** He is adding to a position that is already losing. */
  addingToLosingPosition: boolean;
  tradesToday: number;
  /** His own daily average, from his fills. */
  averageTradesPerDay: number;
  /**
   * Today's move as a multiple of one day's typical move (ATR 14 daily), in
   * hundredths: 250 is 2.5x. An integer, so no float reaches a trigger.
   */
  moveInTypicalDaysHundredths: number;
  /** True when the move ran the same way as this trade. */
  moveSameWay: boolean;
  /** Minutes to the next scheduled event for this instrument; null if none. */
  minutesToNextEvent: number | null;
  /** Hour of the day on his clock (IST). */
  hourIst: number;
}

/**
 * Words a nudge may never contain: a direction to take, or a price to aim at.
 * Checked against every sentence, AI-worded or fixed (spec 04's "no direction"
 * rule, plus the eval set).
 */
export const wordsANudgeMayNotUse: readonly string[] = [
  'buy',
  'sell',
  'long',
  'short',
  'target',
  'upside',
  'downside',
  'rally',
  'crash',
  'bullish',
  'bearish',
  'will rise',
  'will fall',
  'should rise',
  'should fall',
];

/** His average risk over the last 20 trades, or over all of them if fewer. */
export function averageRiskPaise(userId: string): bigint {
  const recent = tradesFor(userId).slice(-20);
  if (recent.length === 0) return 0n;
  const total = recent.reduce((sum, t) => sum + t.riskPaise, 0n);
  return total / BigInt(recent.length);
}

function inQuietHours(hour: number): boolean {
  return hour >= QUIET_HOURS.from || hour < QUIET_HOURS.to;
}

/**
 * The patterns this card matches. Triggers are spec 04's defaults
 * (Assumption), kept as named constants so the owner can move them.
 */
export function matchPatterns(context: NudgeContext): NudgePattern[] {
  // Spec 04's default: automatic strategy and agent trades get no nudge,
  // because the mandate already covers them.
  if (context.source !== 'manual' && context.source !== 'chart') return [];

  const matched: NudgePattern[] = [];
  const average = averageRiskPaise(context.userId);
  const enoughTradesForSizing = tradesFor(context.userId).length >= MINIMUM_PATTERN_TRADES;

  if (context.minutesSinceStopOutHere !== null && context.minutesSinceStopOutHere <= 120) {
    matched.push('revenge_trade');
  }
  if (context.lastTradeLost && enoughTradesForSizing && context.riskPaise > average) {
    matched.push('sizing_up_after_a_loss');
  }
  if (context.wideningOpenStop) matched.push('widening_the_stop');
  if (context.addingToLosingPosition) matched.push('averaging_down');
  if (context.tradesToday > context.averageTradesPerDay + 2) matched.push('overtrading');
  if (context.moveSameWay && context.moveInTypicalDaysHundredths > 200) {
    matched.push('chasing_a_move');
  }
  if (context.minutesToNextEvent !== null && context.minutesToNextEvent <= 30) {
    matched.push('trading_into_an_event');
  }
  if (inQuietHours(context.hourIst)) matched.push('late_night');

  return matched;
}

// ---------------------------------------------------------------------------
// Cost lines, counted from his own trades
// ---------------------------------------------------------------------------

interface Cost {
  parts: NudgeCostPart[];
  /**
   * What this habit has cost him, in paise, used only to order two nudges.
   * Different patterns measure different things, so this is a ranking proxy
   * and never shown as a figure.
   */
  rank: bigint;
}

function closed(trades: TradeRecord[]): TradeRecord[] {
  return trades.filter((t) => t.resultPaise !== null);
}

function wins(trades: TradeRecord[]): number {
  return closed(trades).filter((t) => (t.resultPaise ?? 0n) > 0n).length;
}

function lossTotal(trades: TradeRecord[]): bigint {
  return closed(trades).reduce(
    (sum, t) => (t.resultPaise !== null && t.resultPaise < 0n ? sum - t.resultPaise : sum),
    0n,
  );
}

function averageResult(trades: TradeRecord[]): bigint {
  const done = closed(trades);
  if (done.length === 0) return 0n;
  return done.reduce((sum, t) => sum + (t.resultPaise ?? 0n), 0n) / BigInt(done.length);
}

/** "2 of 6 won, against 9 of 15 otherwise", with no cost line if it was better. */
function winRateCost(pattern: TradeRecord[], others: TradeRecord[]): Cost | undefined {
  const p = closed(pattern);
  const o = closed(others);
  const better = wins(p) * o.length >= wins(o) * p.length;
  if (better) return undefined;
  return {
    parts: [{ text: `${wins(p)} of ${p.length} won, against ${wins(o)} of ${o.length} otherwise` }],
    rank: lossTotal(p),
  };
}

/** His own trades only. The `userId` filter is the signature, not a detail. */
export function costFor(userId: string, pattern: NudgePattern): Cost | undefined {
  return costFromTrades(
    pattern,
    patternTrades(userId, pattern),
    comparisonTrades(userId, pattern),
    averageRiskPaise(userId),
  );
}

/**
 * The counting itself, over two groups of his trades.
 *
 * Separate from `costFor` so the "5 or more, in both groups" rule can be tested
 * at the boundary rather than against whatever the seeded history happens to
 * hold.
 */
export function costFromTrades(
  pattern: NudgePattern,
  tagged: TradeRecord[],
  others: TradeRecord[],
  average: bigint,
): Cost | undefined {
  if (tagged.length < MINIMUM_PATTERN_TRADES || others.length < MINIMUM_COMPARISON_TRADES) {
    return undefined;
  }

  switch (pattern) {
    case 'revenge_trade':
    case 'chasing_a_move':
    case 'late_night':
      return winRateCost(tagged, others);

    case 'sizing_up_after_a_loss': {
      // What the same trades would have lost at his usual size.
      let extra = 0n;
      for (const t of closed(tagged)) {
        const result = t.resultPaise ?? 0n;
        if (result >= 0n || t.riskPaise <= average || t.riskPaise === 0n) continue;
        extra += (-result * (t.riskPaise - average)) / t.riskPaise;
      }
      if (extra <= 0n) return undefined;
      return {
        parts: [
          { text: 'Sizing up cost you ' },
          { paise: extra.toString() },
          { text: ` more than your usual size would have, over ${tagged.length} trades` },
        ],
        rank: extra,
      };
    }

    case 'widening_the_stop': {
      let beyond = 0n;
      let past = 0;
      for (const t of closed(tagged)) {
        const result = t.resultPaise ?? 0n;
        if (result >= 0n) continue;
        const overrun = -result - t.plannedLossPaise;
        if (overrun > 0n) {
          beyond += overrun;
          past += 1;
        }
      }
      if (beyond <= 0n) return undefined;
      return {
        parts: [
          { text: 'Widened stops have cost you ' },
          { paise: beyond.toString() },
          {
            text: ` beyond the loss you planned; ${past} of ${tagged.length} ended past it`,
          },
        ],
        rank: beyond,
      };
    }

    case 'averaging_down': {
      // Capital locked up: margin held, and the days it stayed held. An open
      // trade counts the days so far, so the cost shows before it is a loss.
      const held = tagged.reduce((sum, t) => sum + t.marginPaise, 0n);
      const taggedDays = tagged.reduce((sum, t) => sum + t.daysHeld, 0) / tagged.length;
      const otherDays = others.reduce((sum, t) => sum + t.daysHeld, 0) / others.length;
      const lost = closed(tagged).filter((t) => (t.resultPaise ?? 0n) < 0n).length;
      if (taggedDays <= otherDays) return undefined;
      return {
        parts: [
          {
            text: `${taggedDays.toFixed(1)} days held against ${otherDays.toFixed(1)}, `,
          },
          { paise: held.toString() },
          { text: ` tied up; ${lost} of ${tagged.length} still lost` },
        ],
        rank: held * BigInt(Math.round(taggedDays)),
      };
    }

    case 'overtrading': {
      const busy = averageResult(tagged);
      const normal = averageResult(others);
      if (busy >= normal) return undefined;
      return {
        parts: [
          { text: 'Busy days have averaged ' },
          { paise: busy.toString() },
          { text: ' a trade, against ' },
          { paise: normal.toString() },
          { text: ' on normal days' },
        ],
        rank: (normal - busy) * BigInt(closed(tagged).length),
      };
    }

    case 'trading_into_an_event': {
      const worse = tagged.filter((t) => t.stopFilledWorse).length;
      let gap = 0n;
      for (const t of closed(tagged)) {
        const result = t.resultPaise ?? 0n;
        if (result >= 0n) continue;
        const overrun = -result - t.plannedLossPaise;
        if (overrun > 0n) gap += overrun;
      }
      if (worse === 0) return undefined;
      return {
        parts: [
          {
            text: `${worse} of ${tagged.length} of your event trades filled worse than planned, by `,
          },
          { paise: gap.toString() },
          { text: ' in all' },
        ],
        rank: gap,
      };
    }
  }
}

// ---------------------------------------------------------------------------
// Wording
// ---------------------------------------------------------------------------

/** Whole-word match, so "along" is not read as "long". */
const FORBIDDEN = new RegExp(`\\b(${wordsANudgeMayNotUse.join('|')})\\b`, 'i');

export function namesADirection(sentence: string): boolean {
  return FORBIDDEN.test(sentence);
}

/** Every number in a sentence, so one the model invented can be refused. */
export function numbersIn(sentence: string): string[] {
  return sentence.match(/\d+(?:\.\d+)?/g) ?? [];
}

/**
 * The model's one job: word the fixed sentence differently. It is given the
 * numbers code supplied and nothing else.
 *
 * There is no model key in this environment (Q13), so `callModel` is absent and
 * this returns the fixed wording. When a model is wired in, a reply is used
 * only if it is one sentence, carries no number code did not supply, and names
 * no direction; anything else falls back here.
 */
export function wordNudge(
  pattern: NudgePattern,
  allowedNumbers: readonly string[],
  callModel?: (prompt: string) => string | undefined,
): { text: string; source: 'ai' | 'fixed' } {
  const fixed = { text: FIXED_WORDING[pattern], source: 'fixed' as const };
  if (callModel === undefined) return fixed;

  const reply = callModel(FIXED_WORDING[pattern]);
  if (reply === undefined) return fixed;
  const sentence = reply.trim();
  if (sentence === '' || sentence.length > 160) return fixed;
  if (namesADirection(sentence)) return fixed;
  if (numbersIn(sentence).some((n) => !allowedNumbers.includes(n))) return fixed;
  return { text: sentence, source: 'ai' };
}

// ---------------------------------------------------------------------------
// The whole thing
// ---------------------------------------------------------------------------

export function nudgesFor(
  context: NudgeContext,
  callModel?: (prompt: string) => string | undefined,
): NudgeWire[] {
  const matched = matchPatterns(context);
  const scored = matched.map((pattern) => {
    const cost = costFor(context.userId, pattern);
    const allowed = (cost?.parts ?? [])
      .flatMap((part) => ('text' in part ? numbersIn(part.text) : []))
      .concat(numbersIn(FIXED_WORDING[pattern]));
    const worded = wordNudge(pattern, allowed, callModel);
    return {
      wire: {
        pattern,
        text: worded.text,
        cost: cost?.parts,
        source: worded.source,
      } satisfies NudgeWire,
      rank: cost?.rank ?? 0n,
    };
  });

  return scored
    .sort((a, b) => (b.rank === a.rank ? 0 : b.rank > a.rank ? 1 : -1))
    .slice(0, MAX_NUDGES)
    .map((s) => s.wire);
}

/** The context a plain card from the chart or the ticket arrives with. */
export function defaultContext(
  instrument: string,
  side: Side,
  riskPaise: bigint,
  now: Date,
  source: NudgeContext['source'] = 'manual',
): NudgeContext {
  const hourIst = new Date(now.getTime() + 330 * 60_000).getUTCHours();
  const eventHours = hoursToNextEvent(instrument);
  return {
    userId: OWNER_USER_ID,
    instrument,
    side,
    riskPaise,
    source,
    minutesSinceStopOutHere: null,
    lastTradeLost: false,
    wideningOpenStop: false,
    addingToLosingPosition: false,
    tradesToday: 1,
    averageTradesPerDay: 2,
    moveInTypicalDaysHundredths: 60,
    moveSameWay: false,
    minutesToNextEvent: eventHours === null ? null : Math.round(eventHours * 60),
    hourIst,
  };
}

export { MINIMUM_PATTERN_TRADES, MINIMUM_COMPARISON_TRADES, MAX_NUDGES };
