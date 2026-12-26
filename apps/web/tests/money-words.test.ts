import { describe, expect, it } from 'vitest';

import { feeInRupees } from '../components/trust/why-trace';
import { wholeRupeesIn } from '../lib/why-words';

describe('rupees inside the api sentences', () => {
  it('shows a loss with a true minus joined to its number, in whole rupees', () => {
    const out = wholeRupeesIn('Closing everything now would give you -₹4.13.');
    expect(out).toBe('Closing everything now would give you −⁠₹4.');
    expect(out).not.toContain('-');
    expect(out).not.toContain('.13');
  });

  it('never writes a minus rupee zero', () => {
    expect(wholeRupeesIn('-₹0.30')).toBe('₹0');
  });

  it('gives a fee in whole rupees, and "under ₹1" instead of a zero', () => {
    expect(feeInRupees('₹1.71')).toBe('₹2');
    expect(feeInRupees('₹4.13')).toBe('₹4');
    expect(feeInRupees('₹0.40')).toBe('under ₹1');
  });
});
