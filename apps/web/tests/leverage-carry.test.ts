import { describe, expect, it } from 'vitest';

import { TradeSections } from '@/components/nav/section-tabs';
import { chartReviewHref, ticketReviewHref } from '@/lib/review-href';
import { clampLeverage, parseDraft } from '@/lib/draft';

/**
 * The leverage he picks on the Simple trade screen or the chart's panel is the
 * leverage the card opens on (rule 2: explicit on every order, never above 5x).
 * The review link carries it; the card's own parse clamps it again, so no URL
 * can ask for more than 5x.
 */

const query = (href: string) =>
  Object.fromEntries(new URLSearchParams(href.split('?')[1] ?? '').entries());

const PREVIEW = {
  requestedMaxLossPaise: '50000',
  entry: '3850',
  stop: '3774.1',
  target: '4000',
};

describe('the Simple trade screen hands its leverage to the card', () => {
  it.each([1, 2, 3, 4, 5])('carries %ix into the card', (level) => {
    const href = ticketReviewHref({
      instrument: 'gold',
      side: 'buy',
      preview: PREVIEW,
      orderType: 'market',
      leverage: level,
    });
    expect(href.startsWith('/trade/card?')).toBe(true);
    const draft = parseDraft(query(href));
    expect(draft?.leverage).toBe(level);
    expect(draft?.from).toBe('ticket');
    // Every choice goes with it: the stop and the loss are the server's.
    expect(draft?.stop).toBe('3774.1');
    expect(draft?.maxLossPaise).toBe('50000');
    expect(draft?.side).toBe('buy');
    // A market order carries no entry price.
    expect(draft?.entry).toBeUndefined();
  });

  it('carries the limit price for a limit order', () => {
    const href = ticketReviewHref({
      instrument: 'silver',
      side: 'sell',
      preview: PREVIEW,
      orderType: 'limit',
      leverage: 2,
    });
    const draft = parseDraft(query(href));
    expect(draft?.entry).toBe('3850');
    expect(draft?.orderType).toBe('limit');
    expect(draft?.side).toBe('sell');
    expect(draft?.leverage).toBe(2);
  });

  it('has no review link before the engine has priced it', () => {
    expect(
      ticketReviewHref({
        instrument: 'gold',
        side: 'buy',
        preview: null,
        orderType: 'market',
        leverage: 3,
      }),
    ).toBe('#');
  });
});

describe('the chart hands its leverage to the card', () => {
  it.each([1, 2, 4, 5])('carries %ix into the card', (level) => {
    const href = chartReviewHref({
      instrument: 'gold',
      side: 'sell',
      maxLossPaise: '50000',
      entry: '3850.0',
      stop: '3900.0',
      target: '3750.0',
      leverage: level,
    });
    const draft = parseDraft(query(href));
    expect(draft?.leverage).toBe(level);
    expect(draft?.from).toBe('chart');
    expect(draft?.orderType).toBe('limit');
    expect(draft?.stop).toBe('3900.0');
  });
});

describe('leverage is never above 5x, whatever the link says', () => {
  it('clamps on the way in and out', () => {
    expect(clampLeverage(9)).toBe(5);
    expect(clampLeverage(0)).toBe(1);
    expect(clampLeverage(2.5)).toBe(3);
    expect(clampLeverage(Number.NaN)).toBe(3);
    const href = chartReviewHref({
      instrument: 'gold',
      side: 'buy',
      maxLossPaise: '50000',
      entry: '1',
      stop: '0.9',
      target: '1.2',
      leverage: 8,
    });
    expect(query(href).leverage).toBe('5');
    expect(parseDraft({ ...query(href), leverage: '50' })?.leverage).toBe(5);
  });
});

it('names the first way to trade "Simple"', () => {
  // The label is read from the component's source of truth, not its render.
  expect(TradeSections.toString()).toMatch(/label: ["']Simple["']/);
  expect(TradeSections.toString()).not.toMatch(/label: ["']Ticket["']/);
});
