import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';

import { MarginModeToggle, type MarginModeChoice } from './margin-mode-toggle';
import { TradeCard, type TradeCardData } from './trade-card';

const choices: MarginModeChoice[] = [
  {
    mode: 'isolated',
    title: 'Isolated',
    summary: 'A forced close can only take the money set aside for this trade.',
    forcedClosePct: '19.5',
    forcedCloseCanCostPaise: '280000',
  },
  {
    mode: 'cross',
    title: 'Cross',
    summary: 'Your free balance backs this trade, so the forced close sits further away.',
    forcedClosePct: '84.1',
    forcedCloseCanCostPaise: '1600000',
  },
];

const SAME = 'Your stop and the rupees you can lose at it are the same either way.';

function render(value: 'isolated' | 'cross' = 'isolated', pending = false) {
  return renderToStaticMarkup(
    <MarginModeToggle
      value={value}
      choices={choices}
      sameInBoth={SAME}
      direction="below"
      onChange={() => undefined}
      pending={pending}
    />,
  );
}

describe('MarginModeToggle', () => {
  it('offers exactly two options, isolated first', () => {
    const html = render();
    expect(html.match(/type="radio"/g)).toHaveLength(2);
    expect(html.indexOf('Isolated')).toBeLessThan(html.indexOf('Cross'));
  });

  it('checks the chosen option only', () => {
    const iso = render('isolated');
    expect(iso.match(/checked=""/g)).toHaveLength(1);
    expect(iso).toMatch(/value="isolated"[^>]*checked=""|checked=""[^>]*value="isolated"/);
    expect(render('cross')).toMatch(/value="cross"[^>]*checked=""|checked=""[^>]*value="cross"/);
  });

  it('leads with what does not change', () => {
    const html = render();
    expect(html).toContain(SAME);
    expect(html.indexOf(SAME)).toBeLessThan(html.indexOf('Isolated'));
  });

  it('shows the forced-close distance and the rupees it could take, in rupees first', () => {
    const html = render();
    expect(html).toContain('19.5%');
    expect(html).toContain('84.1%');
    expect(html).toContain('₹2,800');
    expect(html).toContain('₹16,000');
    expect(html).not.toMatch(/\$\d/);
  });

  it('is a labelled group and reports when it is rebuilding the card', () => {
    const html = render('isolated', true);
    expect(html).toContain('<legend');
    expect(html).toContain('Margin mode');
    expect(html).toContain('aria-busy="true"');
    expect(html).toContain('data-margin-mode="isolated"');
  });

  it('does not use jargon a beginner would have to look up', () => {
    expect(render()).not.toMatch(/liquidat|collateral|maintenance/i);
  });
});

describe('TradeCard with the toggle', () => {
  const card: TradeCardData = {
    title: 'Gold, up',
    subtitle: 'Your trade · manual',
    status: { label: 'Ready', tone: 'info' },
    maxLossPaise: 50_000n,
    maxGainPaise: 100_000n,
    costToHoldPaisePerDay: 500n,
    why: { text: 'You chose gold up.', aiFilled: false },
    safety: { text: 'A forced close would hit 19.5% below entry.', protected: true },
    details: [],
    expiresInSeconds: 552,
  };

  it('puts the toggle on the card, before the details', () => {
    const html = renderToStaticMarkup(<TradeCard card={card} marginMode={<p>TOGGLE</p>} />);
    expect(html).toContain('TOGGLE');
    expect(html.indexOf('TOGGLE')).toBeLessThan(html.indexOf('Details: contracts'));
  });

  it('offers no slide while the card is being rebuilt for a new choice', () => {
    const html = renderToStaticMarkup(<TradeCard card={card} pending />);
    expect(html).toContain('Updating your card');
    expect(html).not.toContain('Slide to place');
    expect(renderToStaticMarkup(<TradeCard card={card} />)).toContain('Slide to place');
  });

  it('draws nothing extra without one', () => {
    expect(renderToStaticMarkup(<TradeCard card={card} />)).not.toContain('TOGGLE');
  });
});
