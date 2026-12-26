import { describe, expect, it } from 'vitest';

import { formatMaxLossPaise, formatPaise, toPaise } from '../lib/money';

/**
 * R10 on the display side. The engine owns every figure; this only has to render
 * one without quietly changing it.
 */

describe('toPaise', () => {
  it('takes a bigint unchanged', () => {
    expect(toPaise(12_345_678n)).toBe(12_345_678n);
  });

  it('takes an integer number', () => {
    expect(toPaise(12_345_678)).toBe(12_345_678n);
  });

  it('takes a digit string, because JSON carries paise as a string', () => {
    expect(toPaise('12345678')).toBe(12_345_678n);
    expect(toPaise('-500')).toBe(-500n);
  });

  it('refuses a non-integer number rather than rounding it', () => {
    // 10.5 paise is not a thing. Accepting it would mean inventing a figure.
    expect(toPaise(10.5)).toBeNull();
  });

  it('refuses a decimal string for the same reason', () => {
    expect(toPaise('10.5')).toBeNull();
    expect(toPaise('1e5')).toBeNull();
    expect(toPaise('')).toBeNull();
    expect(toPaise('nonsense')).toBeNull();
  });
});

describe('formatPaise', () => {
  it('groups in lakhs and crores, not thousands', () => {
    // 123456.78 rupees. en-US would render 123,456.78.
    expect(formatPaise(12_345_678n)).toBe('₹1,23,456.78');
  });

  it('renders a crore the Indian way', () => {
    expect(formatPaise(10_000_000_00n)).toBe('₹1,00,00,000.00');
  });

  it('keeps the paise exact at the boundary', () => {
    expect(formatPaise(1n)).toBe('₹0.01');
    expect(formatPaise(99n)).toBe('₹0.99');
    expect(formatPaise(100n)).toBe('₹1.00');
  });

  it('drops the paise part on request', () => {
    expect(formatPaise(12_345_678n, { whole: true })).toBe('₹1,23,457');
  });

  it('puts the minus sign outside the symbol', () => {
    expect(formatPaise(-12_345_678n)).toBe('−₹1,23,456.78');
  });

  it('signs a gain only when asked, and never signs a loss twice', () => {
    expect(formatPaise(500n, { signed: true })).toBe('+₹5.00');
    expect(formatPaise(-500n, { signed: true })).toBe('−₹5.00');
  });

  it('prints a figure that rounds to zero as ₹0, with no sign', () => {
    expect(formatPaise(-40n, { whole: true })).toBe('₹0');
    expect(formatPaise(-40n, { whole: true, signed: true })).toBe('₹0');
  });

  it('shows a dash for a figure it cannot trust', () => {
    expect(formatPaise('10.5')).toBe('—');
  });

  it('stays exact past 2^53 paise', () => {
    // Number.MAX_SAFE_INTEGER is 9007199254740991, so this paise count cannot
    // be held exactly by a JavaScript number. Comparing the digits rather than
    // the grouping keeps the assertion about exactness, which is the point.
    const digits = (s: string) => s.replace(/\D/g, '');

    // 9007199254740993 paise is 90071992547409.93 rupees, which rounds to
    // 90071992547410 whole rupees.
    expect(digits(formatPaise(9_007_199_254_740_993n, { whole: true }))).toBe('90071992547410');

    // And to the paise, nothing is lost.
    expect(digits(formatPaise(9_007_199_254_740_993n))).toBe('900719925474099' + '3');
  });
});

describe('formatMaxLossPaise', () => {
  it('rounds up, so the figure never flatters the trade', () => {
    // 1234.01 rupees of risk must not read as 1234.
    expect(formatMaxLossPaise(123_401n)).toBe('₹1,235');
  });

  it('leaves a whole rupee alone', () => {
    expect(formatMaxLossPaise(123_400n)).toBe('₹1,234');
  });

  it('rounds a single paise up to the next rupee', () => {
    expect(formatMaxLossPaise(1n)).toBe('₹1');
  });

  it('rounds the magnitude up, not towards zero', () => {
    expect(formatMaxLossPaise(-123_401n)).toBe('−₹1,235');
  });
});
