import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';

import { checkTable, WhyTrace } from '../components/trust/why-trace';
import type { WhyResponse } from '../lib/wire/trust';

/**
 * S28's risk checks arrive as `build_trace` sentences, one per check per run.
 * The screen draws them as the design's two-column table; anything it does not
 * recognise is shown as the lines it is.
 */
const LINES = [
  'Check 0: passed. (card build)',
  'Check 1: passed. (card build)',
  'Check 0: passed. (pre send)',
  'Check 1: passed. (pre send)',
  'Check 1: passed. (pre send)',
];

describe('the risk checks table', () => {
  it('groups by check, one column per run, and drops repeats', () => {
    expect(checkTable(LINES)).toEqual([
      { n: 0, card: { passed: true, note: null }, send: { passed: true, note: null } },
      { n: 1, card: { passed: true, note: null }, send: { passed: true, note: null } },
    ]);
  });

  it('keeps a block, with its sentence, over a pass in the same run', () => {
    const rows = checkTable([
      'Check 4: passed. (card build)',
      'Check 4: blocked. Not enough free money. (card build)',
    ]);
    expect(rows?.[0]?.card).toEqual({ passed: false, note: 'Not enough free money.' });
  });

  it('gives up on a line it does not know, so nothing is guessed', () => {
    expect(checkTable([...LINES, 'Something else entirely'])).toBeNull();
    expect(checkTable([])).toBeNull();
  });

  it('renders the table and never a raw uuid in the header', () => {
    const trace: WhyResponse = {
      orderId: '7571851c-1f0f-4152-abb7-15d99561e34c',
      causeRecorded: true,
      mode: 'manual',
      resultPaise: '0',
      sections: [{ title: 'Risk checks', lines: LINES }],
    } as WhyResponse;
    const html = renderToStaticMarkup(<WhyTrace trace={trace} />);
    expect(html).toContain('The safety gate and all 1 check passed, twice.');
    expect(html).toContain('Before sending');
    expect(html).not.toContain('7571851c');
    expect(html).not.toContain('Check 0: passed');
  });
});
