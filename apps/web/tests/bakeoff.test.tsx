import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';

import { BakeoffReadoutTable } from '../components/admin/bakeoff-readout';
import { asPercent, decodeBakeoff } from '../lib/api/decode/bakeoff';

/** The shape `fortitude_api.admin_reports.build_bakeoff` sends. */
const answer = {
  from: '2026-11-24T00:00:00+00:00',
  to: '2026-12-07T23:59:59.999999+00:00',
  weeks: '2.00',
  warning: '3 events without a starting point',
  rows: [
    {
      mode: 'manual',
      cells: {
        all: {
          starting_point: 'all',
          traders: 10,
          repeat_use: 8,
          completion: '0.74',
          clarity: '4.50',
          missed_approvals: null,
          safety_incidents: 0,
          ai_cost_per_active_trader_week_paise: '2200',
        },
        news: {
          starting_point: 'news',
          traders: 2,
          repeat_use: 1,
          completion: 'n<3',
          clarity: 'n<3',
          missed_approvals: 'n<3',
          safety_incidents: 0,
          ai_cost_per_active_trader_week_paise: null,
        },
      },
      bars: {
        repeat_use: true,
        completion: true,
        clarity: true,
        missed_approvals: null,
        safety: true,
        cost: true,
        hours_to_fix: null,
      },
      failed_bars: 0,
      flagged: false,
      hours_note: 'Hours to fix: not entered',
    },
    { mode: 'agent', no_data: 'No data', cells: {}, bars: null },
  ],
};

describe('the bake-off readout (S34, Z3)', () => {
  it('reads the api’s rows, cells and the bars it judged', () => {
    const d = decodeBakeoff(answer);
    expect(d.rows[0]?.label).toBe('Simple ticket');
    expect(d.rows[0]?.cells.all?.costPaise).toBe('2200');
    expect(d.rows[0]?.bars?.missed_approvals).toBeNull();
    expect(d.rows[1]?.noData).toBe('No data');
  });

  it('turns a rate into a percent without a float, and passes n<3 through', () => {
    expect(asPercent('0.74')).toBe('74%');
    expect(asPercent('1.00')).toBe('100%');
    expect(asPercent('0.3')).toBe('30%');
    expect(asPercent('n<3')).toBe('n<3');
    expect(asPercent(null)).toBeNull();
  });

  it('says pass and miss in words as well as colour, in rupees', () => {
    const html = renderToStaticMarkup(<BakeoffReadoutTable data={decodeBakeoff(answer)} />);
    expect(html).toContain('8 of 10');
    expect(html).toContain('74%');
    expect(html).toContain('₹22');
    expect(html).toContain('(passes)');
    expect(html).toContain('No data');
    expect(html).toContain('3 events without a starting point');
    expect(html).toContain('reworked, not dropped');
  });
});
