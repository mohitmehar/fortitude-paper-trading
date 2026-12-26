import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { StopMoveLine, WhyTrace } from '../components/trust/why-trace';
import { decodeWhy } from '../lib/api/decode/trust';
import { stopStatusOf } from '../lib/api/decode/trade';
import { CONTACT_IN_USE_SENTENCE, requestAccess } from '../lib/api/onboarding';
import { plainAlertTitle } from '../lib/alert-words';
import { isStopMoveLine, parseCardLine, tidy } from '../lib/why-words';

/** The api's new shapes (PR #54), covered by fixtures because the local api is older. */

const WHY = {
  order_id: 'FT-1119-0024',
  cause_recorded: true,
  mode: 'manual',
  result_paise: null,
  sections: [
    { title: 'Cause', lines: ['You placed this with a tap.'] },
    {
      title: 'Orders and states',
      lines: [
        'FT-1119-0024: entry, limit',
        '  19 Nov 01:51: filled (venue)',
        '19 Nov 02:10: Stop moved from 3800 to 3790: at risk ₹491 to ₹815.',
        '19 Nov 02:20: Stop move to 3700 refused: it would have risked ₹3,905.',
      ],
    },
  ],
  stop_moves: [
    {
      at: '2026-11-19T20:40:00+00:00',
      from_price: '3800',
      to_price: '3790',
      previous_at_risk_paise: 49100,
      at_risk_paise: 81500,
      verdict: 'passed',
    },
    {
      at: '2026-11-19T20:50:00+00:00',
      from_price: '3790',
      to_price: '3700',
      previous_at_risk_paise: null,
      at_risk_paise: 390500,
      verdict: 'refused',
    },
  ],
};

describe('stop moves on the why page', () => {
  it('decodes stop_moves, and an older api without them gives none', () => {
    const why = decodeWhy(WHY);
    expect(why.stopMoves).toHaveLength(2);
    expect(why.stopMoves[0]).toMatchObject({ verdict: 'passed', atRiskPaise: '81500' });
    expect(why.stopMoves[1]?.previousAtRiskPaise).toBeNull();
    expect(decodeWhy({ ...WHY, stop_moves: undefined }).stopMoves).toEqual([]);
  });

  it('says a passed move in rupees', () => {
    const [move] = decodeWhy(WHY).stopMoves;
    const html = renderToStaticMarkup(<StopMoveLine move={move!} rate={null} />);
    expect(html).toContain('You moved the stop');
    expect(html).toContain('at risk went from');
    expect(html).toContain('₹491');
    expect(html).toContain('₹815');
  });

  it('says a refused move and that the old stop stayed', () => {
    const move = decodeWhy(WHY).stopMoves[1]!;
    const html = renderToStaticMarkup(<StopMoveLine move={move} rate={null} />);
    expect(html).toContain('A wider stop was refused');
    expect(html).toContain('₹3,905');
    expect(html).toContain('stayed where it was');
  });

  it('draws the structured moves and drops the same moves written as sentences', () => {
    const html = renderToStaticMarkup(<WhyTrace trace={decodeWhy(WHY)} />);
    expect(html.match(/data-part="stop-move"/g)).toHaveLength(2);
    expect(html).not.toContain('Stop moved from');
    expect(html).not.toContain('Stop move to 3700');
  });

  it('keeps the sentences when the api sent no structured moves', () => {
    const html = renderToStaticMarkup(<WhyTrace trace={decodeWhy({ ...WHY, stop_moves: [] })} />);
    expect(html).toContain('Stop moved from');
  });

  it('knows a stop-move sentence from any other', () => {
    expect(
      isStopMoveLine('19 Nov 02:10: Stop moved from 3800 to 3790: at risk ₹491 to ₹815.'),
    ).toBe(true);
    expect(isStopMoveLine('A nudge was shown: late_night.')).toBe(false);
  });
});

describe('the check count', () => {
  it('names the system gate apart from the eight checks, as /limits does', () => {
    const lines = ['0', '1', '2', '3', '4', '5', '6', '7', '8'].flatMap((n) => [
      `Check ${n}: passed. (card build)`,
      `Check ${n}: passed. (pre send)`,
    ]);
    const html = renderToStaticMarkup(
      <WhyTrace
        trace={decodeWhy({
          ...WHY,
          sections: [{ title: 'Risk checks', lines }],
        })}
      />,
    );
    expect(html).toContain('The safety gate and all 8 checks passed, twice.');
    expect(html).toContain('Gate');
    expect(html).not.toContain('All 9');
  });
});

describe('closes', () => {
  it('shows the cause the api sent and never invents one', () => {
    const html = renderToStaticMarkup(
      <WhyTrace
        trace={decodeWhy({
          ...WHY,
          sections: [{ title: 'Cause', lines: ['Closed with Close everything at 2:10.'] }],
        })}
      />,
    );
    expect(html).toContain('Closed with Close everything at 2:10.');
  });
});

describe('instrument names from the api', () => {
  it('drops the fund note from the why page, the card line and alert titles', () => {
    expect(tidy('Silver (tracks the SLV silver fund) stop')).toBe('Silver stop');
    expect(
      parseCardLine(
        'The card showed long Oil (tracks the USO oil fund); the most you could lose was ₹291.00.',
      )?.name,
    ).toBe('Oil');
    expect(plainAlertTitle('Silver (tracks the SLV silver fund) long filled')).toBe(
      'Your Silver buy was filled',
    );
  });
});

describe('stop_status on a placed order', () => {
  it('reads the three words and nothing else', () => {
    expect(stopStatusOf('in_place')).toBe('in_place');
    expect(stopStatusOf('after_fill')).toBe('after_fill');
    expect(stopStatusOf('not_confirmed')).toBe('not_confirmed');
    expect(stopStatusOf('resting')).toBeNull();
    expect(stopStatusOf(undefined)).toBeNull();
  });
});

describe('requesting access with a mobile that is in use', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('says so plainly, asks for another, and does not say whose', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response(
            JSON.stringify({ error: { code: 'contact_in_use', message: 'Some other sentence.' } }),
            { status: 409, headers: { 'content-type': 'application/json' } },
          ),
      ),
    );
    const r = await requestAccess({
      name: 'Ravi',
      email: 'ravi@example.com',
      mobile: '9812345673',
      note: null,
    } as never);
    expect(r.ok).toBe(false);
    if (!r.ok) {
      expect(r.code).toBe('contact_in_use');
      expect(r.message).toBe(CONTACT_IN_USE_SENTENCE);
      expect(r.message).toMatch(/already used with another account/);
      expect(r.message).toMatch(/different one/);
    }
  });
});

describe('feedback link', () => {
  it('carries the page he came from, and stays plain on the feedback page', async () => {
    const { feedbackHref } = await import('../components/app-shell');
    expect(feedbackHref('/positions')).toBe('/feedback?from=/positions');
    expect(feedbackHref('/feedback')).toBe('/feedback');
    expect(feedbackHref('//evil.com')).toBe('/feedback');
  });
});
