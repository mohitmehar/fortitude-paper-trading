import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';

import { TradeCard, type TradeCardData } from './trade-card';

const base: TradeCardData = {
  title: 'Gold, up',
  subtitle: 'Your trade · manual',
  status: { label: 'Ready', tone: 'info' },
  maxLossPaise: 50_000n,
  maxGainPaise: 100_000n,
  gapWarning: 'Could be more if the price jumps past your stop while the US market is shut',
  costToHoldPaisePerDay: 500n,
  why: { text: 'You chose gold up.', aiFilled: false },
  safety: {
    text: 'A forced close would hit 24% below entry; your stop is 1.5% below.',
    protected: true,
  },
  details: [
    { key: 'Size', value: '30 contracts' },
    { key: 'Stop', value: '$2,340.50' },
  ],
  expiresInSeconds: 552,
};

describe('TradeCard', () => {
  it('lays out the risk band, rows and footer', () => {
    const html = renderToStaticMarkup(<TradeCard card={base} />);
    expect(html).toContain('Gold, up');
    expect(html).toContain('Most you can lose');
    expect(html).toContain('text-[34px]');
    expect(html).toContain('text-down');
    expect(html).toContain('₹500');
    expect(html).toContain('₹1,000');
    expect(html).toContain('About ₹5 a day');
    expect(html).toContain('Slide to place · ₹500 at risk');
    expect(html).toContain('Expires in 9:12');
    expect(html).toContain('role="note"');
  });
  it('keeps details closed by default and opens them on request', () => {
    expect(renderToStaticMarkup(<TradeCard card={base} />)).toContain('aria-expanded="false"');
    const open = renderToStaticMarkup(<TradeCard card={base} defaultOpen />);
    expect(open).toContain('aria-expanded="true"');
    expect(open).toContain('30 contracts');
    expect(open).toContain('bg-high');
  });
  it('slide is enabled with no amber values', () => {
    expect(renderToStaticMarkup(<TradeCard card={base} />)).not.toContain('disabled=""');
  });
  it('slide is disabled while the AI-filled Why is unconfirmed', () => {
    const html = renderToStaticMarkup(
      <TradeCard card={{ ...base, why: { text: 'Gold fell 2% today', aiFilled: true } }} />,
    );
    expect(html).toContain('disabled=""');
    expect(html).toContain('Tap to confirm');
    expect(html).toContain('Confirm the 1 amber value first.');
  });
  it('slide is disabled while an AI-filled detail is unconfirmed', () => {
    const html = renderToStaticMarkup(
      <TradeCard
        defaultOpen
        card={{ ...base, details: [{ key: 'Stop', value: '$2,340.50', aiFilled: true }] }}
      />,
    );
    expect(html).toContain('disabled=""');
  });
});

describe('TradeCard placement', () => {
  it('never claims a placement on its own', () => {
    const html = renderToStaticMarkup(<TradeCard card={base} />);
    expect(html).toContain('Slide to place');
    expect(html).not.toContain('Sent to');
    expect(html).not.toContain('Placed');
  });
  it('shows only what the parent hands it, in place of the slide', () => {
    const html = renderToStaticMarkup(
      <TradeCard card={base} outcome={<p>Filled 3 contracts.</p>} />,
    );
    expect(html).toContain('Filled 3 contracts.');
    expect(html).not.toContain('Slide to place');
  });
  it('shows the refusal above a slide that is still there', () => {
    const html = renderToStaticMarkup(
      <TradeCard card={base} refusal="You already have the most open trades allowed." />,
    );
    expect(html).toContain('You already have the most open trades allowed.');
    expect(html).toContain('Slide to place');
  });
  it('offers no second slide while waiting for the server', () => {
    const html = renderToStaticMarkup(<TradeCard card={base} sending />);
    expect(html).toContain('Placing');
    expect(html).not.toContain('Slide to place');
  });
});

describe('TradeCard explained terms', () => {
  it('draws the card’s words through the screen’s explainer, and as-is without one', () => {
    const plain = renderToStaticMarkup(<TradeCard card={base} defaultOpen />);
    expect(plain).toContain('A forced close would hit 24% below entry');
    expect(plain).not.toContain('data-explained');

    const html = renderToStaticMarkup(
      <TradeCard
        card={base}
        defaultOpen
        explainText={(text) => <span data-explained="yes">{text}</span>}
      />,
    );
    // The safety line, the hero's sub-line, the cost-to-hold note, and both detail keys.
    expect(html.match(/data-explained="yes"/g)?.length).toBe(5);
    expect(html).toContain('A forced close would hit 24% below entry');
    expect(html).toContain('About ₹5 a day');
  });
});
