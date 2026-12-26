import { describe, expect, it } from 'vitest';

import { usdIn, usdPrice } from '../lib/usd';

describe('dollar prices at the tick', () => {
  it('rounds the api decimals to the tick', () => {
    expect(usdPrice('3884.50555332')).toBe('3884.51');
    expect(usdPrice('3884.50455332')).toBe('3884.50');
    expect(usdPrice('1999.999')).toBe('2000.00');
  });
  it('leaves a price already at the tick, and anything that is not a price', () => {
    expect(usdPrice('3884.5')).toBe('3884.5');
    expect(usdPrice('2000')).toBe('2000');
    expect(usdPrice('n/a')).toBe('n/a');
  });
  it('rounds dollar prices inside a sentence', () => {
    expect(usdIn('Mark $3884.50555332, entry $3880.1')).toBe('Mark $3884.51, entry $3880.1');
  });
});
