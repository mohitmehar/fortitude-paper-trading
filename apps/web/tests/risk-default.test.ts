import { describe, expect, it } from 'vitest';

import {
  clampRiskPaise,
  perTradeLimitFromBody,
  perTradeLimitPaise,
  riskChips,
  startingRiskRupees,
} from '../lib/risk-default';

describe('the suggested risk never exceeds his per-trade limit', () => {
  const rows = [
    { id: 'day', paise: 150000 },
    { id: 'per_trade', paise: 25000 },
  ];

  it('reads the per-trade limit from the account limits', () => {
    expect(perTradeLimitPaise(rows)).toBe(25000n);
    expect(perTradeLimitPaise([{ id: 'day', paise: 1 }])).toBeNull();
    expect(perTradeLimitPaise(undefined)).toBeNull();
    expect(perTradeLimitFromBody({ account_limits: rows })).toBe(25000n);
    expect(perTradeLimitFromBody({})).toBeNull();
  });

  it('clamps the default to the limit, and leaves it alone when there is room or no limit', () => {
    expect(clampRiskPaise('50000', 25000n)).toBe('25000');
    expect(clampRiskPaise('50000', 100000n)).toBe('50000');
    expect(clampRiskPaise('50000', null)).toBe('50000');
  });

  it('starts the ticket at min(Rs 500, limit) in whole rupees', () => {
    expect(startingRiskRupees(25000n)).toBe('250');
    expect(startingRiskRupees(null)).toBe('500');
    expect(startingRiskRupees(100000n)).toBe('500');
  });

  it('offers no chip above the limit', () => {
    expect(riskChips(25000n, ['250', '1000'])).toEqual(['250']);
    expect(riskChips(20000n, ['250', '1000'])).toEqual([]);
    expect(riskChips(null, ['250', '1000'])).toEqual(['250', '1000']);
  });
});
