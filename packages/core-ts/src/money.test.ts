import { describe, expect, it } from 'vitest';
import {
  decimalsOf,
  formatCompact,
  formatFundingRate,
  formatLeverage,
  formatMoney,
  formatPercent,
  formatPrice,
  formatQuantity,
  formatSignedMoney,
} from './money';

describe('formatMoney', () => {
  it('keeps the ticker on crypto amounts', () => {
    // "$" on a USDT figure invites reading it as dollars, which it is not.
    expect(formatMoney('1234.56', 'USDT')).toBe('1,234.56 USDT');
  });

  it('groups rupees the Indian way', () => {
    expect(formatMoney('123456.78', 'INR')).toBe('₹1,23,456.78');
  });

  it('groups everything else the Western way', () => {
    expect(formatMoney('123456.78', 'USDT')).toBe('123,456.78 USDT');
  });

  it('uses each currency’s own precision', () => {
    expect(formatMoney('0.12345678', 'BTC')).toBe('0.12345678 BTC');
  });

  it('renders a dash rather than NaN for a malformed figure', () => {
    expect(formatMoney('not-a-number', 'USDT')).toBe('—');
  });
});

describe('formatSignedMoney', () => {
  it('always shows the direction of a gain or loss', () => {
    expect(formatSignedMoney('12.5', 'USDT')).toBe('+12.50 USDT');
    expect(formatSignedMoney('-12.5', 'USDT')).toBe('-12.50 USDT');
  });
});

describe('formatCompact', () => {
  it('uses lakh and crore for rupees', () => {
    expect(formatCompact(45_600_000, 'INR')).toBe('₹4.56 Cr');
    expect(formatCompact(123_000, 'INR')).toBe('₹1.23 L');
  });

  it('uses K, M and B for everything else', () => {
    expect(formatCompact(45_600_000, 'USDT')).toBe('45.60M USDT');
    expect(formatCompact(2_500_000_000, 'USDT')).toBe('2.50B USDT');
    expect(formatCompact(1_500, 'USDT')).toBe('1.50K USDT');
  });

  it('carries the sign', () => {
    expect(formatCompact(-45_600_000, 'INR')).toBe('-₹4.56 Cr');
  });
});

describe('decimalsOf', () => {
  it('reads the precision out of a tick or step size', () => {
    expect(decimalsOf('0.5')).toBe(1);
    expect(decimalsOf('0.001')).toBe(3);
    expect(decimalsOf('1')).toBe(0);
    expect(decimalsOf('100')).toBe(0);
  });

  it('ignores padding zeros a venue may send', () => {
    expect(decimalsOf('0.00100')).toBe(3);
    expect(decimalsOf('0.500')).toBe(1);
  });
});

describe('formatPrice', () => {
  it('renders at the contract’s own tick, not a fixed two places', () => {
    expect(formatPrice('65432.1', '0.5')).toBe('65,432.1');
    // A small-cap alt whose only moving digits are the eighth decimal.
    expect(formatPrice('0.00001234', '0.00000001')).toBe('0.00001234');
  });
});

describe('formatQuantity', () => {
  it('renders at the contract’s step size', () => {
    expect(formatQuantity('1.5', '0.001')).toBe('1.500');
    expect(formatQuantity('3', '1')).toBe('3');
  });
});

describe('formatFundingRate', () => {
  it('keeps enough decimals for a rate to be visible at all', () => {
    // At two decimals this would read "+0.00%", which is the wrong impression.
    expect(formatFundingRate(0.0001)).toBe('+0.0100%');
    expect(formatFundingRate(-0.000075)).toBe('-0.0075%');
  });
});

describe('formatPercent', () => {
  it('always shows direction', () => {
    expect(formatPercent(0.0124)).toBe('+1.24%');
    expect(formatPercent(-0.0037)).toBe('-0.37%');
    expect(formatPercent(0)).toBe('0.00%');
  });

  it('renders a dash for an undefined change', () => {
    expect(formatPercent(Number.NaN)).toBe('—');
  });
});

describe('formatLeverage', () => {
  it('writes leverage the way traders do', () => {
    expect(formatLeverage(10)).toBe('10x');
    expect(formatLeverage(2.5)).toBe('2.5x');
    expect(formatLeverage(0)).toBe('—');
  });
});
