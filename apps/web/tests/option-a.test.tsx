import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';

import { PriceLine, StopAndTarget, StopOddsStrip } from '@/components/trade/option-a';
import { decodePastDays, decodeSizedExtras } from '@/lib/api/decode/sized';
import type { PreviewResponse, SizedResponse } from '@/lib/contracts';
import { ticketReviewHref } from '@/lib/review-href';
import { parseDraft } from '@/lib/draft';

/**
 * Option A (`docs/design/kisa/trade-options.html`): the stop from sign-up on
 * every trade, leverage or capital on one slider. The engine sends every
 * figure; these tests hold the browser to reading them as sent, saying "not
 * enough history" rather than guessing, and carrying the leverage into the card.
 */

const WIRE = {
  capital_paise: 2_000_000,
  leverage: 2,
  position_paise: 4_000_000,
  target_multiple: '2',
  stop_pct: '1.2500',
  target_pct: '2.5000',
  stop_hit: {
    status: 'ok',
    pct: '1.2500',
    days_requested: 90,
    days_found: 90,
    count: 15,
    message: null,
    source: 'venue',
  },
  target_reached: {
    status: 'ok',
    pct: '2.5000',
    days_requested: 90,
    days_found: 90,
    count: 4,
    message: null,
    source: 'venue',
  },
  choices: {
    capital_min_paise: 1_000_000,
    capital_max_paise: 5_000_000,
    capital_step_paise: 500_000,
    default_capital_paise: 2_000_000,
    default_leverage: 2,
    target_multiples: ['1.5', '2', '3'],
  },
};

function preview(over: Partial<PreviewResponse> = {}): PreviewResponse {
  return {
    instrument: 'gold',
    side: 'buy',
    title: 'Gold, up',
    contracts: '4',
    leverage: 2,
    maxLossPaise: '99800',
    requestedMaxLossPaise: '100000',
    targetGainPaise: '196500',
    fundingPerDayPaise: '1200',
    feesWithGstPaise: '4800',
    marginPaise: '1990000',
    nearestSize: false,
    entry: '4124',
    stop: '4072.4',
    target: '4227.1',
    entryPaise: '34960000',
    stopPaise: '34522000',
    targetPaise: '35834000',
    liquidationPrice: '2100',
    marginMode: 'isolated',
    marginModes: [],
    orderType: 'market',
    rests: false,
    sameInBoth: '',
    safetyLine: '',
    why: '',
    checks: [],
    allowed: true,
    details: [],
    expiresInSeconds: 600,
    ...over,
  };
}

function sized(over: Partial<SizedResponse> = {}): SizedResponse {
  const extras = decodeSizedExtras(WIRE);
  if (extras === null) throw new Error('fixture does not decode');
  return { preview: preview(), ...extras, ...over };
}

describe('the sized answer is read as sent, or not at all', () => {
  it('reads the counts for this trade, and the choices', () => {
    const got = decodeSizedExtras(WIRE);
    expect(got?.leverage).toBe(2);
    expect(got?.capitalPaise).toBe('2000000');
    expect(got?.stopHit).toEqual({ kind: 'known', count: 15, days: 90, pct: '1.2500' });
    expect(got?.targetReached).toEqual({ kind: 'known', count: 4, days: 90, pct: '2.5000' });
    expect(got?.choices.defaultLeverage).toBe(2);
  });

  it('refuses a leverage above 5x, a count above the days, or a missing count', () => {
    expect(decodeSizedExtras({ ...WIRE, leverage: 6 })).toBeNull();
    expect(decodeSizedExtras({ ...WIRE, stop_hit: { ...WIRE.stop_hit, count: 91 } })).toBeNull();
    expect(decodeSizedExtras({ ...WIRE, stop_hit: { ...WIRE.stop_hit, count: null } })).toBeNull();
    expect(decodeSizedExtras({ ...WIRE, target_multiple: '4' })).toBeNull();
    expect(decodeSizedExtras({ ...WIRE, capital_paise: '20,000' })).toBeNull();
  });

  it('keeps "not enough history" as its own state, with the sentence the api sent', () => {
    const short = decodePastDays({
      status: 'not_enough_history',
      pct: '1.2500',
      days_requested: 90,
      days_found: 44,
      count: null,
      message: 'Not enough past data for this stop.',
      source: 'venue',
    });
    expect(short).toEqual({
      kind: 'not_enough_history',
      daysFound: 44,
      days: 90,
      message: 'Not enough past data for this stop.',
      pct: '1.2500',
    });
  });
});

describe('what the screen shows', () => {
  it('leads with the rupees lost at the stop and made at the target', () => {
    const html = renderToStaticMarkup(<StopAndTarget sized={sized()} pending={false} />);
    expect(html).toContain('Lose at the stop');
    expect(html).toContain('Make at the target');
    expect(html).toContain('2× the stop distance');
    expect(html).toContain('href="/limits"');
    expect(html).toMatch(/−.*₹998/);
    expect(html).toMatch(/\+.*₹1,965/);
    expect(html).toContain('After fees');
  });

  it('draws the stop, entry and target with each count', () => {
    const html = renderToStaticMarkup(<PriceLine sized={sized()} />);
    expect(html).toContain('Stop ₹3,45,220');
    expect(html).toContain('Entry ₹3,49,600');
    expect(html).toContain('Target ₹3,58,340');
    expect(html).toContain('1.25% · hit 15/90');
    expect(html).toContain('2.50% · reached 4/90');
  });

  it('shows one dot a day, filled for the days the stop was hit', () => {
    const html = renderToStaticMarkup(<StopOddsStrip sized={sized()} name="Gold" />);
    expect(html).toContain('Hit on about 15 of the last 90 days');
    expect(html.match(/<i /g)?.length).toBe(90);
    expect(html.match(/bg-risk/g)?.length).toBe(15);
    expect(html).toContain('Past days, not a forecast');
  });

  it('says there is not enough history instead of drawing dots', () => {
    const html = renderToStaticMarkup(
      <StopOddsStrip
        sized={sized({
          stopHit: {
            kind: 'not_enough_history',
            daysFound: 44,
            days: 90,
            message: 'Not enough past data for this stop.',
            pct: '1.2500',
          },
        })}
        name="Oil"
      />,
    );
    expect(html).toContain('Not enough history to count yet');
    expect(html).toContain('44 of the 90 days');
    expect(html).not.toContain('<i ');
  });
});

describe('Review carries the engine-placed stop and the chosen leverage', () => {
  for (const level of [1, 2, 3, 4, 5]) {
    it(`at ${level}x`, () => {
      const s = sized({ leverage: level, preview: preview({ leverage: level }) });
      const href = ticketReviewHref({
        instrument: 'gold',
        side: 'buy',
        preview: s.preview,
        orderType: 'market',
        leverage: s.leverage,
      });
      const draft = parseDraft(Object.fromEntries(new URLSearchParams(href.split('?')[1])));
      expect(draft?.leverage).toBe(level);
      expect(draft?.stop).toBe('4072.4');
      expect(draft?.target).toBe('4227.1');
      expect(draft?.maxLossPaise).toBe('100000');
    });
  }
});
