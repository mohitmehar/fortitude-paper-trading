import { describe, expect, it } from 'vitest';
import example from '../../examples/strategy_spec.v1.valid.json';
import {
  ignoresFunding,
  isRunnable,
  strategySpecSchema,
  unconfirmedAssumptions,
  type StrategySpec,
} from './index';

/**
 * The real test here is the assignment itself: if the TypeScript types drift
 * from the JSON Schema, this file stops compiling and `npm run typecheck`
 * fails. The runtime assertions below are a second, cheaper net.
 */
const spec = example as StrategySpec;

describe('the worked example', () => {
  it('satisfies the TypeScript StrategySpec type', () => {
    expect(spec.name).toBe('BTC breakout v2');
    expect(spec.venue).toBe('DELTA');
    expect(spec.timeframe).toBe('1h');
  });

  it('names a side, because perps are symmetric', () => {
    expect(spec.direction).toBe('long');
  });

  it('declares leverage and margin mode explicitly', () => {
    expect(spec.position.leverage).toBe(5);
    expect(spec.position.margin_mode).toBe('isolated');
  });

  it('charges real funding rather than ignoring it', () => {
    expect(spec.costs.funding).toBe('actual');
    expect(ignoresFunding(spec)).toBe(false);
  });

  it('is not runnable while its assumptions are unconfirmed', () => {
    expect(isRunnable(spec)).toBe(false);
    expect(unconfirmedAssumptions(spec)).toHaveLength(2);
  });

  it('flags the leverage it chose, since that is the real risk', () => {
    const texts = unconfirmedAssumptions(spec).map((a) => a.text);
    expect(texts.some((t) => t.includes('5x'))).toBe(true);
  });

  it('becomes runnable once the trader confirms', () => {
    const confirmed: StrategySpec = {
      ...spec,
      assumptions: (spec.assumptions ?? []).map((a) => ({ ...a, confirmed: true })),
    };
    expect(isRunnable(confirmed)).toBe(true);
  });
});

describe('ignoresFunding', () => {
  it('detects the setting the results card must warn about', () => {
    const reckless: StrategySpec = { ...spec, costs: { ...spec.costs, funding: 'ignore' } };
    expect(ignoresFunding(reckless)).toBe(true);
  });

  it('is false for a fixed what-if rate', () => {
    const whatIf: StrategySpec = {
      ...spec,
      costs: { ...spec.costs, funding: { fixed_rate_per_interval: 0.0001 } },
    };
    expect(ignoresFunding(whatIf)).toBe(false);
  });
});

describe('the shared schema', () => {
  it('is the same file the Python engine loads', () => {
    expect(strategySpecSchema.$id).toContain('strategy_spec.v1.json');
  });

  it('requires the perp-specific fields the engine depends on', () => {
    expect(strategySpecSchema.required).toEqual(
      expect.arrayContaining(['venue', 'direction', 'position', 'costs']),
    );
  });

  it('offers the crypto timeframes', () => {
    expect(strategySpecSchema.$defs.timeframe.enum).toEqual(
      expect.arrayContaining(['1m', '4h', '12h', '1d']),
    );
  });
});
