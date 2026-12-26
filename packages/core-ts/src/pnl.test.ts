import { describe, expect, it } from 'vitest';
import {
  distanceToLiquidation,
  initialMargin,
  liquidationPrice,
  notional,
  percentChange,
  projectedFunding,
  returnOnEquity,
  unrealisedPnl,
  type PositionInputs,
} from './pnl';

/** 2 BTC long at 100, 10x, 0.5% maintenance margin. */
const long: PositionInputs = {
  side: 'LONG',
  quantity: 2,
  entryPrice: 100,
  leverage: 10,
  maintenanceMarginRate: 0.005,
};
const short: PositionInputs = { ...long, side: 'SHORT' };

describe('margin and notional', () => {
  it('computes position value and the margin behind it', () => {
    expect(notional(2, 100)).toBe(200);
    expect(initialMargin(long)).toBeCloseTo(20);
  });

  it('shrinks the margin as leverage rises', () => {
    expect(initialMargin({ ...long, leverage: 20 })).toBeCloseTo(10);
  });
});

describe('unrealisedPnl', () => {
  it('pays a long when price rises and a short when it falls', () => {
    expect(unrealisedPnl(long, 110)).toBeCloseTo(20);
    expect(unrealisedPnl(short, 90)).toBeCloseTo(20);
  });

  it('loses symmetrically', () => {
    expect(unrealisedPnl(long, 90)).toBeCloseTo(-20);
    expect(unrealisedPnl(short, 110)).toBeCloseTo(-20);
  });
});

describe('returnOnEquity', () => {
  it('multiplies the price move by the leverage', () => {
    // A 10% move at 10x doubles the margin.
    expect(returnOnEquity(long, 110)).toBeCloseTo(1.0);
    expect(returnOnEquity(long, 90)).toBeCloseTo(-1.0);
  });
});

describe('liquidationPrice', () => {
  it('sits just under a 10x long', () => {
    // 100 x (1 - 0.1) / (1 - 0.005) = 90.4523
    expect(liquidationPrice(long)).toBeCloseTo(90.4523, 3);
  });

  it('sits just above a 10x short', () => {
    // 100 x (1 + 0.1) / (1 + 0.005) = 109.4527
    expect(liquidationPrice(short)).toBeCloseTo(109.4527, 3);
  });

  it('closes in as leverage rises', () => {
    const tight = liquidationPrice({ ...long, leverage: 50 });
    expect(tight).toBeGreaterThan(liquidationPrice(long));
    // 50x long liquidates about 2% away, not 9.5%.
    expect(distanceToLiquidation({ ...long, leverage: 50 })).toBeCloseTo(0.0151, 3);
  });

  it('reports roughly a 9.5% buffer at 10x, which is the risk in one number', () => {
    expect(distanceToLiquidation(long)).toBeCloseTo(0.0955, 3);
  });

  it('rejects leverage the maintenance margin cannot support', () => {
    // 1/0.005 = 200x is the ceiling; beyond it a position opens liquidatable.
    expect(() => liquidationPrice({ ...long, leverage: 300 })).toThrow(/exceeds/);
  });
});

describe('projectedFunding', () => {
  it('charges the long and credits the short at a positive rate', () => {
    // notional 200 x 0.0001 x 3 settlements = 0.06
    expect(projectedFunding(long, 0.0001, 3)).toBeCloseTo(0.06);
    expect(projectedFunding(short, 0.0001, 3)).toBeCloseTo(-0.06);
  });

  it('flips when the rate is negative', () => {
    expect(projectedFunding(long, -0.0001, 3)).toBeCloseTo(-0.06);
  });

  it('costs nothing before the first settlement', () => {
    expect(projectedFunding(long, 0.0001, 0)).toBe(0);
  });

  it('can outweigh the trade: a week at 10x, held flat', () => {
    // 21 settlements at 0.05% on 200 notional = 2.10, against 20 of margin.
    // That is 10.5% of the margin burnt without the price moving at all.
    const cost = projectedFunding(long, 0.0005, 21);
    expect(cost / initialMargin(long)).toBeCloseTo(0.105, 3);
  });
});

describe('guards', () => {
  it('rejects a negative quantity, because side carries direction', () => {
    expect(() => initialMargin({ ...long, quantity: -1 })).toThrow(/positive/);
  });

  it('rejects a zero or negative price', () => {
    expect(() => initialMargin({ ...long, entryPrice: 0 })).toThrow(/entryPrice/);
  });

  it('rejects a maintenance rate outside 0 to 1', () => {
    expect(() => liquidationPrice({ ...long, maintenanceMarginRate: 1.5 })).toThrow(/fraction/);
  });
});

describe('percentChange', () => {
  it('computes a fractional change', () => {
    expect(percentChange(110, 100)).toBeCloseTo(0.1);
  });

  it('returns null rather than Infinity when there is no base', () => {
    expect(percentChange(1, 0)).toBeNull();
    expect(percentChange(1, Number.NaN)).toBeNull();
  });
});
