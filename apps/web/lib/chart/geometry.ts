/**
 * Where the three order lines may sit, and what a drag does to the other two.
 *
 * This is **price geometry only**. Not one line of it touches rupees: the
 * figures beside the lines come back from `POST /api/v1/cards/preview`, and
 * nothing here could produce one. Dollar prices are plain numbers, which is
 * what a chart library wants; a rupee never is (R10).
 *
 * Spec 04's drag rules, which are the point of the whole screen:
 *
 * | Drag       | What happens                                                |
 * | ---------- | ----------------------------------------------------------- |
 * | the entry  | the stop and target keep their distance; the trade resizes  |
 * | the stop   | the rupee loss stays fixed, so the trade resizes instead    |
 * | the target | only "could make" changes                                   |
 *
 * The second one is the one that surprises people, and it is why the browser
 * must not size the trade: the rupees he accepts losing are the input, the
 * contracts are the server's answer.
 */

import type { OrderLine, Side } from '../contracts';

export interface Lines {
  entry: number;
  stop: number;
  target: number;
}

/** How many decimals a tick size implies: "0.01" is two. */
export function tickDecimals(tick: string): number {
  const dot = tick.indexOf('.');
  if (dot === -1) return 0;
  return tick.length - dot - 1;
}

/**
 * A price on the tick, as a string, so it survives the round trip without
 * picking up the usual binary-fraction tail.
 */
export function snapToTick(price: number, tick: string): string {
  const size = Number(tick);
  if (!Number.isFinite(size) || size <= 0 || !Number.isFinite(price)) {
    return price.toString();
  }
  const steps = Math.round(price / size);
  return (steps * size).toFixed(tickDecimals(tick));
}

export function snapped(price: number, tick: string): number {
  return Number(snapToTick(price, tick));
}

/** A stop is on the loss side: below the entry for a buy, above for a sell. */
export function stopOnLossSide(side: Side, entry: number, stop: number): boolean {
  return side === 'buy' ? stop < entry : stop > entry;
}

/** A target is on the gain side. */
export function targetOnGainSide(side: Side, entry: number, target: number): boolean {
  return side === 'buy' ? target > entry : target < entry;
}

/**
 * A forced close has to sit at least three stop distances away (D2 check 3).
 * The distance a forced close sits from entry is `1/leverage` less what the
 * venue keeps back, which is why a far stop and high leverage cannot both hold.
 */
export function forcedCloseFraction(leverage: number, maintenanceFraction: string): number {
  const keep = Number(maintenanceFraction);
  if (leverage < 1 || !Number.isFinite(keep)) return 0;
  return 1 / leverage - keep;
}

export function bufferOk(
  entry: number,
  stop: number,
  leverage: number,
  maintenanceFraction: string,
): boolean {
  if (entry <= 0) return false;
  const stopFraction = Math.abs(entry - stop) / entry;
  return forcedCloseFraction(leverage, maintenanceFraction) >= stopFraction * 3;
}

/**
 * Keep a dragged stop somewhere it is allowed to be: on the loss side, at
 * least one tick from the entry, and inside the forced-close buffer. Returns
 * the price it may go to and, when it had to be held back, the one sentence
 * that says why.
 */
export function clampStop(
  side: Side,
  lines: Lines,
  wanted: number,
  tick: string,
  leverage: number,
  maintenanceFraction: string,
): { stop: number; note?: string } {
  const size = Number(tick) || 0;
  const nearest = side === 'buy' ? lines.entry - size : lines.entry + size;
  let stop = snapped(wanted, tick);

  if (!stopOnLossSide(side, lines.entry, stop)) {
    return {
      stop: snapped(nearest, tick),
      note: `A stop for a ${side === 'buy' ? 'buy' : 'sell'} must be ${
        side === 'buy' ? 'below' : 'above'
      } the price.`,
    };
  }

  if (!bufferOk(lines.entry, stop, leverage, maintenanceFraction)) {
    const furthest = forcedCloseFraction(leverage, maintenanceFraction) / 3;
    const limit = side === 'buy' ? lines.entry * (1 - furthest) : lines.entry * (1 + furthest);
    stop = snapped(limit, tick);
    return { stop, note: `Too far to keep a safe buffer at ${leverage}x.` };
  }

  return { stop };
}

/** A target has to stay on the gain side; nothing else constrains it. */
export function clampTarget(
  side: Side,
  lines: Lines,
  wanted: number,
  tick: string,
): { target: number; note?: string } {
  const size = Number(tick) || 0;
  const target = snapped(wanted, tick);
  if (targetOnGainSide(side, lines.entry, target)) return { target };
  const nearest = side === 'buy' ? lines.entry + size : lines.entry - size;
  return {
    target: snapped(nearest, tick),
    note: `A target for a ${side} sits ${side === 'buy' ? 'above' : 'below'} your entry.`,
  };
}

/**
 * Apply a drag. The entry carries its stop and target along; the stop and the
 * target move alone. Every result is on the tick.
 */
export function dragLine(
  line: OrderLine,
  side: Side,
  lines: Lines,
  wanted: number,
  tick: string,
  leverage: number,
  maintenanceFraction: string,
): { lines: Lines; note?: string } {
  if (line === 'entry') {
    const entry = snapped(wanted, tick);
    const moved = entry - lines.entry;
    return {
      lines: {
        entry,
        stop: snapped(lines.stop + moved, tick),
        target: snapped(lines.target + moved, tick),
      },
    };
  }
  if (line === 'stop') {
    const result = clampStop(side, lines, wanted, tick, leverage, maintenanceFraction);
    return { lines: { ...lines, stop: result.stop }, note: result.note };
  }
  const result = clampTarget(side, lines, wanted, tick);
  return { lines: { ...lines, target: result.target }, note: result.note };
}
