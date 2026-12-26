import { describe, expect, it } from 'vitest';

import {
  bufferOk,
  clampStop,
  dragLine,
  forcedCloseFraction,
  snapToTick,
  stopOnLossSide,
  targetOnGainSide,
  tickDecimals,
  type Lines,
} from '../lib/chart/geometry';

/**
 * The chart's drag geometry: which side a line may sit on, where a stop is held
 * back, how a drag carries the other lines. These are the pure rules the chart
 * uses to feel right while a line moves.
 *
 * What used to sit beside them - 200 drags priced by a TypeScript copy of the
 * engine and compared to a floating-point sum of the same formula - is gone with
 * the copy. The rupee figures on screen are the api's, and the engine's own
 * tests (services/engine) are where its arithmetic is held to account; a second
 * implementation here could only drift from it.
 */

describe('tick snapping and the sides a line may sit on', () => {
  it('snaps to the tick, with the right number of decimals', () => {
    expect(snapToTick(2501.44, '0.1')).toBe('2501.4');
    expect(snapToTick(2501.46, '0.1')).toBe('2501.5');
    expect(snapToTick(30.4249, '0.01')).toBe('30.42');
    expect(tickDecimals('0.1')).toBe(1);
    expect(tickDecimals('1')).toBe(0);
  });

  it('knows which side of the entry a stop and a target belong on', () => {
    expect(stopOnLossSide('buy', 100, 95)).toBe(true);
    expect(stopOnLossSide('buy', 100, 105)).toBe(false);
    expect(stopOnLossSide('sell', 100, 105)).toBe(true);
    expect(targetOnGainSide('buy', 100, 110)).toBe(true);
    expect(targetOnGainSide('sell', 100, 110)).toBe(false);
  });

  it('measures the forced-close distance from the leverage and what is kept back', () => {
    expect(forcedCloseFraction(5, '0.005')).toBeCloseTo(0.195, 6);
    expect(forcedCloseFraction(1, '0.005')).toBeCloseTo(0.995, 6);
    expect(bufferOk(100, 99, 5, '0.005')).toBe(true);
    expect(bufferOk(100, 90, 5, '0.005')).toBe(false);
  });
});

describe('the drag rules', () => {
  const lines: Lines = { entry: 100, stop: 95, target: 110 };

  it('dragging the entry carries the stop and target with it', () => {
    const moved = dragLine('entry', 'buy', lines, 102, '0.01', 5, '0.005');
    expect(moved.lines).toEqual({ entry: 102, stop: 97, target: 112 });
    expect(moved.note).toBeUndefined();
  });

  it('dragging the stop moves only the stop', () => {
    const moved = dragLine('stop', 'buy', lines, 97, '0.01', 5, '0.005');
    expect(moved.lines).toEqual({ entry: 100, stop: 97, target: 110 });
  });

  it('dragging the target moves only the target', () => {
    const moved = dragLine('target', 'buy', lines, 115, '0.01', 5, '0.005');
    expect(moved.lines).toEqual({ entry: 100, stop: 95, target: 115 });
  });

  it('holds a stop back when it crosses the entry, with one sentence', () => {
    const moved = dragLine('stop', 'buy', lines, 101, '0.01', 5, '0.005');
    expect(moved.lines.stop).toBe(99.99);
    expect(moved.note).toBe('A stop for a buy must be below the price.');
  });

  it('holds a stop back at the forced-close buffer, with one sentence', () => {
    const moved = dragLine('stop', 'buy', lines, 50, '0.01', 5, '0.005');
    expect(moved.note).toBe('Too far to keep a safe buffer at 5x.');
    expect(bufferOk(100, moved.lines.stop, 5, '0.005')).toBe(true);
  });

  it('holds a target back when it crosses the entry', () => {
    const moved = dragLine('target', 'sell', lines, 101, '0.01', 5, '0.005');
    expect(moved.note).toContain('sits below your entry');
  });

  it('clamps a sell stop above the entry too', () => {
    const sell: Lines = { entry: 100, stop: 105, target: 90 };
    expect(clampStop('sell', sell, 99, '0.01', 5, '0.005').note).toBeDefined();
    expect(clampStop('sell', sell, 102, '0.01', 5, '0.005').note).toBeUndefined();
  });
});
