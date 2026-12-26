/**
 * His own trading history, as the server will read it. **Server only.**
 *
 * This stands in for `fills`, `positions` and `trade_pattern_tags`. Two things
 * about it are rules rather than convenience:
 *
 * - **Never pooled.** Every accessor takes a `userId` and filters on it. There
 *   is no function here that returns rows for more than one trader, and
 *   `apps/web/tests/nudges.test.ts` fails the build if one appears.
 * - **Patterns are tagged at entry,** which is what `trade_pattern_tags` holds.
 *   Cost lines are then counted from the tags rather than re-derived from
 *   timestamps, so the screen and the habit profile agree by construction.
 */

import type { NudgePattern, Side } from '../contracts';

export const OWNER_USER_ID = 'user-owner';
/** A second seeded trader, so a test can prove the two never mix. */
export const OTHER_USER_ID = 'user-other';

export interface TradeRecord {
  id: string;
  userId: string;
  instrument: string;
  side: Side;
  /** The trading day it was opened on (00:00 UTC boundary). */
  day: string;
  openedAt: string;
  closedAt: string | null;
  /** What he chose to risk. */
  riskPaise: bigint;
  /** What the card said he could lose at the stop. */
  plannedLossPaise: bigint;
  /** Realised result; null while the trade is open. */
  resultPaise: bigint | null;
  marginPaise: bigint;
  daysHeld: number;
  /** The stop filled worse than its price (a gap, or thin book). */
  stopFilledWorse: boolean;
  patterns: NudgePattern[];
}

/**
 * One seeded row: [day offset, risk in rupees, result in rupees or null,
 * margin in rupees, days held, stop filled worse, patterns].
 *
 * Rupees are multiplied to paise once, here, so no figure below is a float.
 */
type Row = [number, number, number | null, number, number, boolean, NudgePattern[]];

const P = 100n;

function build(userId: string, prefix: string, rows: Row[]): TradeRecord[] {
  return rows.map((row, index) => {
    const [dayOffset, risk, result, margin, daysHeld, worse, patterns] = row;
    const opened = new Date(Date.UTC(2026, 9, 1 + dayOffset, 9 + (index % 12), 15));
    const closed =
      result === null ? null : new Date(opened.getTime() + daysHeld * 86_400_000 + 3_600_000);
    return {
      id: `${prefix}-${String(index + 1).padStart(3, '0')}`,
      userId,
      instrument: ['gold', 'silver', 'crude', 'nvdax'][index % 4],
      side: index % 3 === 0 ? 'sell' : 'buy',
      day: opened.toISOString().slice(0, 10),
      openedAt: opened.toISOString(),
      closedAt: closed === null ? null : closed.toISOString(),
      riskPaise: BigInt(risk) * P,
      plannedLossPaise: BigInt(risk) * P,
      resultPaise: result === null ? null : BigInt(result) * P,
      marginPaise: BigInt(margin) * P,
      daysHeld,
      stopFilledWorse: worse,
      patterns,
    };
  });
}

/**
 * Sixty-six trades for the owner. Each of the eight patterns has six tagged
 * trades, which clears the "5 or more" floor, and eighteen are untagged, which
 * is the comparison group.
 *
 * The eight blocks are deliberately worse than the clean one, because a cost
 * line only shows when the habit cost him something. A fixture where a habit
 * came out ahead would hide half the feature.
 */
const OWNER_ROWS: Row[] = [
  // Eighteen clean trades: the comparison group every cost line is measured
  // against. Twelve of them won, which is roughly how he trades when he is not
  // doing any of the eight things below.
  [0, 500, 900, 4000, 1, false, []],
  [0, 500, -500, 4000, 1, false, []],
  [1, 480, 760, 3800, 1, false, []],
  [1, 500, 1020, 4200, 2, false, []],
  [2, 500, -500, 4000, 1, false, []],
  [2, 520, 640, 4100, 1, false, []],
  [3, 500, 880, 4000, 1, false, []],
  [3, 500, -500, 4000, 1, false, []],
  [4, 500, 740, 4000, 2, false, []],
  [4, 500, 690, 4000, 1, false, []],
  [5, 500, -500, 4000, 1, false, []],
  [5, 500, 1120, 4000, 2, false, []],
  [6, 500, 830, 4000, 1, false, []],
  [6, 500, -500, 4000, 1, false, []],
  [7, 500, 950, 4000, 1, false, []],
  [7, 500, 610, 4000, 1, false, []],
  [8, 500, -500, 4000, 1, false, []],
  [8, 500, 1040, 4000, 2, false, []],
  // Revenge: six, one winner.
  [9, 500, -500, 4000, 1, false, ['revenge_trade']],
  [9, 500, -500, 4000, 1, false, ['revenge_trade']],
  [10, 500, 820, 4000, 1, false, ['revenge_trade']],
  [11, 500, -500, 4000, 1, false, ['revenge_trade']],
  [12, 500, -500, 4000, 1, false, ['revenge_trade']],
  [13, 500, -500, 4000, 1, false, ['revenge_trade']],
  // Sizing up after a loss: six, risked about twice his average.
  [14, 1000, -1000, 8000, 1, false, ['sizing_up_after_a_loss']],
  [15, 1100, -1100, 8600, 1, false, ['sizing_up_after_a_loss']],
  [16, 980, 1400, 7900, 1, false, ['sizing_up_after_a_loss']],
  [17, 1050, -1050, 8300, 1, false, ['sizing_up_after_a_loss']],
  [18, 1000, -1000, 8000, 1, false, ['sizing_up_after_a_loss']],
  [19, 1200, -1200, 9400, 1, false, ['sizing_up_after_a_loss']],
  // Widening the stop: six, four ended past the planned loss.
  [20, 500, -820, 4000, 2, true, ['widening_the_stop']],
  [21, 500, -910, 4000, 2, true, ['widening_the_stop']],
  [22, 500, -640, 4000, 1, false, ['widening_the_stop']],
  [23, 500, 760, 4000, 1, false, ['widening_the_stop']],
  [24, 500, -1180, 4000, 3, true, ['widening_the_stop']],
  [25, 500, -720, 4000, 2, false, ['widening_the_stop']],
  // Averaging down: six, one still open, three losses.
  [26, 500, -900, 6000, 4, false, ['averaging_down']],
  [27, 500, -1100, 6200, 5, false, ['averaging_down']],
  [28, 500, 780, 5800, 3, false, ['averaging_down']],
  [29, 500, -980, 6400, 6, false, ['averaging_down']],
  [30, 500, 620, 5600, 3, false, ['averaging_down']],
  [31, 500, null, 6000, 4, false, ['averaging_down']],
  // Overtrading: six, all on two busy days, and they averaged a loss.
  [32, 400, -400, 3200, 1, false, ['overtrading']],
  [32, 400, -400, 3200, 1, false, ['overtrading']],
  [32, 400, -400, 3200, 1, false, ['overtrading']],
  [33, 400, -400, 3200, 1, false, ['overtrading']],
  [33, 400, -400, 3200, 1, false, ['overtrading']],
  [33, 400, 150, 3200, 1, false, ['overtrading']],
  // Chasing a move: six, one winner.
  [34, 500, -500, 4000, 1, false, ['chasing_a_move']],
  [35, 500, -500, 4000, 1, false, ['chasing_a_move']],
  [36, 500, 840, 4000, 1, false, ['chasing_a_move']],
  [37, 500, -500, 4000, 1, false, ['chasing_a_move']],
  [38, 500, -500, 4000, 1, false, ['chasing_a_move']],
  [39, 500, -500, 4000, 1, false, ['chasing_a_move']],
  // Trading into an event: six, four stops filled worse than planned.
  [40, 500, -760, 4000, 1, true, ['trading_into_an_event']],
  [41, 500, -820, 4000, 1, true, ['trading_into_an_event']],
  [42, 500, 900, 4000, 1, false, ['trading_into_an_event']],
  [43, 500, -690, 4000, 1, true, ['trading_into_an_event']],
  [44, 500, -1240, 4000, 1, true, ['trading_into_an_event']],
  [45, 500, 610, 4000, 1, false, ['trading_into_an_event']],
  // Late night: six, one winner.
  [46, 500, -500, 4000, 1, false, ['late_night']],
  [47, 500, -500, 4000, 1, false, ['late_night']],
  [48, 500, 780, 4000, 1, false, ['late_night']],
  [49, 500, -500, 4000, 1, false, ['late_night']],
  [50, 500, -500, 4000, 1, false, ['late_night']],
  [51, 500, -500, 4000, 1, false, ['late_night']],
];

/** The other trader. Different figures on purpose, so a leak is obvious. */
const OTHER_ROWS: Row[] = [
  [0, 900, 2500, 7000, 1, false, ['revenge_trade']],
  [1, 900, 2500, 7000, 1, false, ['revenge_trade']],
  [2, 900, 2500, 7000, 1, false, ['revenge_trade']],
  [3, 900, 2500, 7000, 1, false, ['revenge_trade']],
  [4, 900, 2500, 7000, 1, false, ['revenge_trade']],
  [5, 900, 2500, 7000, 1, false, []],
  [6, 900, 2500, 7000, 1, false, []],
];

const ALL: readonly TradeRecord[] = [
  ...build(OWNER_USER_ID, 'FT-own', OWNER_ROWS),
  ...build(OTHER_USER_ID, 'FT-oth', OTHER_ROWS),
];

/** Every accessor goes through here, so none can forget the filter. */
export function tradesFor(userId: string): TradeRecord[] {
  return ALL.filter((t) => t.userId === userId);
}

export function patternTrades(userId: string, pattern: NudgePattern): TradeRecord[] {
  return tradesFor(userId).filter((t) => t.patterns.includes(pattern));
}

/** His other trades: the comparison group every cost line needs. */
export function comparisonTrades(userId: string, pattern: NudgePattern): TradeRecord[] {
  return tradesFor(userId).filter((t) => !t.patterns.includes(pattern));
}

/** Per-pattern counts for the habit profile in Settings (S32). */
export function habitProfile(userId: string): { pattern: NudgePattern; trades: number }[] {
  return habitProfileFrom(tradesFor(userId));
}

/**
 * The same counts over a given set of trades.
 *
 * Resetting the habit profile clears the **tags**, not the fills: the reset is
 * this function over trades whose `patterns` are empty, which is why it can
 * return nothing while every trade is still there.
 */
export function habitProfileFrom(
  trades: TradeRecord[],
): { pattern: NudgePattern; trades: number }[] {
  const counts = new Map<NudgePattern, number>();
  for (const trade of trades) {
    for (const pattern of trade.patterns) {
      counts.set(pattern, (counts.get(pattern) ?? 0) + 1);
    }
  }
  return [...counts.entries()]
    .map(([pattern, trades]) => ({ pattern, trades }))
    .sort((a, b) => b.trades - a.trades);
}

// ---------------------------------------------------------------------------
// Chart markers: his own entries and exits (T3)
// ---------------------------------------------------------------------------

/**
 * Where his past entries and exits sit on a series, as bar offsets from the
 * oldest bar. Offsets rather than timestamps, so a marker always lands inside
 * the fixture's visible range whatever resolution is showing.
 */
export const MARKER_OFFSETS: readonly { offset: number; kind: 'entry' | 'exit'; text: string }[] = [
  { offset: 34, kind: 'entry', text: 'You opened here' },
  { offset: 58, kind: 'exit', text: 'Target reached' },
  { offset: 96, kind: 'entry', text: 'You opened here' },
  { offset: 118, kind: 'exit', text: 'Stopped out' },
];
