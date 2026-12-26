import { describe, expect, it } from 'vitest';

import { isActive } from '@/components/app-shell';
import {
  AUTOMATE_SECTIONS,
  POSITIONS_SECTIONS,
  sectionActive,
  type Section,
} from '@/components/nav/section-tabs';

const active = (sections: readonly Section[], path: string) =>
  sections.filter((s) => sectionActive(path, s)).map((s) => s.label);

describe('section tabs', () => {
  it('marks exactly one Automate section, including on a detail page', () => {
    expect(active(AUTOMATE_SECTIONS, '/automate')).toEqual(['Overview']);
    expect(active(AUTOMATE_SECTIONS, '/rules/r_1/run')).toEqual(['Your rules']);
    expect(active(AUTOMATE_SECTIONS, '/strategies/gold-trend')).toEqual(['Strategies']);
    expect(active(AUTOMATE_SECTIONS, '/agent/activity')).toEqual(['Event agent']);
  });

  it('does not take a lookalike path for a section', () => {
    expect(active(AUTOMATE_SECTIONS, '/rulesx')).toEqual([]);
  });

  it('puts order history under Positions, in the sections and the tab bar', () => {
    expect(active(POSITIONS_SECTIONS, '/positions')).toEqual(['Open trades']);
    expect(active(POSITIONS_SECTIONS, '/orders/FT-1/why')).toEqual(['History']);
    expect(isActive('/orders/FT-1/why', ['/positions', '/orders'])).toBe(true);
  });
});
