import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';

import { NudgeList } from '../components/nudge-list';

/**
 * The real nudge engine (T12) sends reasons and may send no cost at all. Both
 * shapes render; a missing cost draws no cost line rather than failing.
 */
describe('NudgeList', () => {
  it('renders reasons as bullets, skips a null cost, and offers fewer tips', () => {
    const html = renderToStaticMarkup(
      <NudgeList
        cardId="card-1"
        nudges={[
          {
            pattern: 'sizing_up_after_a_loss',
            text: 'This is twice your usual size, right after a stop-out.',
            reasons: ['Your last 20 trades risked less.', 'Yesterday hit its stop.'],
            cost: null,
            source: 'fixed',
          },
        ]}
      />,
    );
    expect(html).toContain('Your last 20 trades risked less.');
    expect(html).toContain('<li');
    expect(html).toContain('Wait 30 minutes');
    expect(html).toContain('Fewer tips like this');
  });

  it('renders the older shape, with a cost in paise and no reasons', () => {
    const html = renderToStaticMarkup(
      <NudgeList
        nudges={[
          {
            pattern: 'revenge_trade',
            text: 'Third trade in 20 minutes.',
            cost: [{ text: 'Trades like this cost you ' }, { paise: '138000' }],
            source: 'fixed',
          },
        ]}
      />,
    );
    expect(html).toContain('₹1,380');
  });
});
