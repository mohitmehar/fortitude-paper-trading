import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';

import { describeCostToHold, formatRupees } from './money';
import { MoneyText } from './money-text';

describe('formatRupees', () => {
  it('groups in lakhs and crores', () => {
    // 12,345,678 paise = Rs 1,23,456.78
    expect(formatRupees(12_345_678n)).toBe('₹1,23,456.78');
  });
  it('accepts a digit string and an integer number', () => {
    expect(formatRupees('50000')).toBe('₹500.00');
    expect(formatRupees(50000)).toBe('₹500.00');
  });
  it('refuses a float rather than rounding it', () => {
    expect(formatRupees(500.5)).toBe('—');
    expect(formatRupees('12.5')).toBe('—');
  });
  it('stays exact beyond 2^53', () => {
    // 900719925474099300 paise = Rs 9,007,199,254,740,993
    expect(formatRupees(900_719_925_474_099_300n, { whole: true })).toBe(
      '₹9,00,71,99,25,47,40,993',
    );
  });
  it('rounds loss up, gain down, otherwise to nearest', () => {
    // 50,001 paise = Rs 500.01
    expect(formatRupees(50_001n, { whole: true, round: 'up' })).toBe('₹501');
    expect(formatRupees(50_099n, { whole: true, round: 'down' })).toBe('₹500');
    expect(formatRupees(50_050n, { whole: true })).toBe('₹501');
    expect(formatRupees(50_049n, { whole: true })).toBe('₹500');
  });
  it('signs and negates', () => {
    expect(formatRupees(12_300n, { signed: true, whole: true })).toBe('+₹123');
    expect(formatRupees(-12_300n, { whole: true })).toBe('−₹123');
  });
  it('uses a true minus, never a hyphen', () => {
    expect(formatRupees(-112_000n, { whole: true })).toBe('−₹1,120');
    expect(formatRupees(-112_000n)).not.toContain('-');
  });
  it('prints a figure that rounds to zero as ₹0, with no sign', () => {
    expect(formatRupees(-40n, { whole: true })).toBe('₹0');
    expect(formatRupees(-49n, { whole: true, signed: true })).toBe('₹0');
    expect(formatRupees(30n, { whole: true, signed: true })).toBe('₹0');
    expect(formatRupees(0n, { signed: true })).toBe('₹0.00');
    // Rounding up away from zero keeps the sign.
    expect(formatRupees(-40n, { whole: true, round: 'up' })).toBe('−₹1');
  });
});

describe('describeCostToHold', () => {
  it('covers the three wordings in the spec', () => {
    expect(describeCostToHold(50n)).toBe('Less than ₹1 a day');
    expect(describeCostToHold(500n)).toBe('About ₹5 a day');
    expect(describeCostToHold(-300n)).toBe('Pays you about ₹3 a day');
  });
});

describe('MoneyText', () => {
  it('renders mono text and a tone', () => {
    const html = renderToStaticMarkup(<MoneyText paise={50_000n} tone="down" />);
    expect(html).toContain('num');
    expect(html).toContain('text-down');
    expect(html).toContain('₹500.00');
  });
  it('keeps the minus with its number', () => {
    const html = renderToStaticMarkup(<MoneyText paise={-50_000n} />);
    expect(html).toContain('whitespace-nowrap');
    expect(html).toContain('−₹500.00');
  });
});
