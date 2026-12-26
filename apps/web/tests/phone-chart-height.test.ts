import { describe, expect, it } from 'vitest';

import {
  PHONE_CHART_MAX,
  PHONE_CHART_MIN,
  SHEET_COLLAPSED_PX,
  phoneChartHeight,
} from '../lib/chart/phone-height';

describe('the phone chart ends above the collapsed trade sheet', () => {
  it('leaves exactly the sheet and the tab bar below the chart', () => {
    const h = phoneChartHeight({ viewportHeight: 844, chartTop: 330, tabBar: 58 });
    expect(330 + h + 58 + SHEET_COLLAPSED_PX).toBeLessThanOrEqual(844);
  });

  it('is shorter on a short phone, but never below a usable chart', () => {
    const tall = phoneChartHeight({ viewportHeight: 844, chartTop: 330, tabBar: 58 });
    const short = phoneChartHeight({ viewportHeight: 740, chartTop: 330, tabBar: 58 });
    expect(short).toBeLessThan(tall);
    expect(phoneChartHeight({ viewportHeight: 500, chartTop: 330, tabBar: 58 })).toBe(
      PHONE_CHART_MIN,
    );
  });

  it('never grows past the desktop height', () => {
    expect(phoneChartHeight({ viewportHeight: 2000, chartTop: 100, tabBar: 58 })).toBe(
      PHONE_CHART_MAX,
    );
  });
});
