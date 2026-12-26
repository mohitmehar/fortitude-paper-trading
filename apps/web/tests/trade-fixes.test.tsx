import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';

import { PlacedOutcome, PlacedSheet } from '../components/trade-card-flow';
import { setupLeftHalfway } from '../components/shell-live';
import { TradeConsequences } from '../components/trade-consequences';
import { blockSentence } from '../lib/block-sentence';
import { istClock, istTick } from '../lib/chart/labels';
import type { PreviewResponse } from '../lib/contracts';
import { instrumentAlias } from '../lib/instruments';
import { priceToPaise, rupeeTicks } from '../lib/server/prices';
import { feesWithGst } from '../lib/server/trade-api';
import type { PlacedView } from '../lib/api/decode/trade';

/**
 * The trade screens' behaviours from the persona and design audits: rupees
 * first after a fill, one honest state for a resting limit, a blocked draft
 * that is not dressed as a trade, India's clock on the chart, and one rupee
 * conversion shared by the scale, the pills and the filled average.
 */

const MARK = '3850';
const MARK_PAISE = '34650000'; // ₹3,46,500 a unit at ₹90 a dollar

function preview(over: Partial<PreviewResponse> = {}): PreviewResponse {
  return {
    cardId: 'c1',
    instrument: 'gold',
    side: 'buy',
    title: 'Gold, up',
    contracts: '49',
    leverage: 3,
    maxLossPaise: '49100',
    requestedMaxLossPaise: '50000',
    targetGainPaise: '98200',
    fundingPerDayPaise: '1100',
    feesWithGstPaise: '500',
    marginPaise: '342600',
    nearestSize: false,
    entry: '3850',
    stop: '3774.1',
    target: '4000',
    entryPaise: '34650000',
    stopPaise: '33966900',
    targetPaise: '36000000',
    liquidationPrice: '3127.04',
    marginMode: 'isolated',
    marginModes: [],
    orderType: 'market',
    rests: false,
    sameInBoth: 'Same.',
    safetyLine: 'A forced close would hit 19.5% below entry; your stop is 2% below.',
    why: 'Because.',
    checks: [],
    allowed: true,
    details: [],
    expiresInSeconds: 600,
    ...over,
  };
}

const placed = (over: Partial<PlacedView> = {}): PlacedView => ({
  cardId: 'c1',
  marginMode: 'isolated',
  placed: true,
  message: 'Your trade is placed with its stop.',
  blockReason: null,
  entryOrderId: 'o1',
  stopOrderId: 'o2',
  protected: true,
  filledContracts: 49,
  averageEntry: '3884.52',
  stopStatus: null,
  ...over,
});

describe('one rupee conversion', () => {
  it('prices a dollar price at the api’s rate, half away from zero', () => {
    expect(priceToPaise('3850', MARK, MARK_PAISE)).toBe('34650000');
    expect(priceToPaise('3800', MARK, MARK_PAISE)).toBe('34200000');
    expect(priceToPaise('3884.52', MARK, MARK_PAISE)).toBe('34960680');
    expect(priceToPaise('abc', MARK, MARK_PAISE)).toBeNull();
    expect(priceToPaise('3850', MARK, '0')).toBeNull();
  });

  it('places round-rupee scale labels at the dollar price the rate gives them', () => {
    const ticks = rupeeTicks('3700', '3900', MARK, MARK_PAISE, '0.01');
    expect(ticks.length).toBeGreaterThan(4);
    for (const t of ticks) {
      // A round rupee figure, placed at its own dollar price.
      expect(BigInt(t.paise) % 100n).toBe(0n);
      expect(priceToPaise(t.price, MARK, MARK_PAISE)).not.toBeNull();
    }
    // 0 is the coarsest set of steps; finer levels are sets of their own.
    expect(ticks.some((t) => t.level === 0)).toBe(true);
    expect(Math.max(...ticks.map((t) => t.level))).toBeGreaterThan(0);
  });

  it('has a level that gives a zoomed-in window four to nine labels, not two', () => {
    // A long history (about ₹3.1 lakh to ₹3.9 lakh a unit) with the screen zoomed
    // into a window about ₹8,000 tall: some level must fit 4 to 9 labels in it.
    const ticks = rupeeTicks('3450', '4350', MARK, MARK_PAISE, '0.01');
    const lo = 34_300_000n;
    const hi = 35_100_000n;
    const inWindow = ticks.filter((t) => BigInt(t.paise) >= lo && BigInt(t.paise) <= hi);
    const counts = [0, 1, 2, 3, 4, 5].map((l) => inWindow.filter((t) => t.level === l).length);
    expect(counts.some((c) => c >= 4 && c <= 9)).toBe(true);
  });
});

describe('the chart keeps India’s clock', () => {
  // 19:50 UTC on 18 Nov is 01:20 on 19 Nov in India, not 19:50.
  const at = Date.parse('2026-11-18T19:50:00Z') / 1000;
  it('draws bar times in Asia/Kolkata', () => {
    expect(istClock(at)).toBe('01:20');
    expect(istTick(at, 3)).toBe('01:20');
    expect(istTick(at, 2)).toMatch(/19 Nov/);
  });
});

describe('a draft the app is blocking', () => {
  const overLimit = preview({
    allowed: false,
    blockReason: 'Your account is down ₹0 today. Everything is paused until 05:30.',
    checks: [
      {
        id: 2,
        name: 'size_and_per_trade_limit',
        passed: false,
        hard: true,
        reason: 'That risks ₹25,000, above your ₹500 limit for one trade.',
      },
      {
        id: 7,
        name: 'loss_budgets_and_stopouts',
        passed: false,
        hard: true,
        reason: 'Everything is paused until 05:30.',
      },
    ],
  });

  it('leads with the per-trade limit sentence, which names the limit in rupees', () => {
    expect(blockSentence(overLimit)).toBe(
      'That risks ₹25,000, above your ₹500 limit for one trade.',
    );
  });

  it('says so at the hero, with no tradable loss, no profit tile and no success tick', () => {
    const html = renderToStaticMarkup(<TradeConsequences preview={overLimit} />);
    expect(html).toContain('Over your limit');
    expect(html).toContain('above your ₹500 limit');
    expect(html).not.toContain('Most you can lose');
    expect(html).not.toContain('Could make');
    expect(html).not.toContain('✓');
    expect(html).not.toContain('paused');
  });

  it('shows the margin it would set aside when it can be placed', () => {
    const html = renderToStaticMarkup(<TradeConsequences preview={preview()} />);
    expect(html).toContain('margin-required');
    expect(html).toContain('₹3,426');
  });
});

describe('after the slide', () => {
  it('leads with rupees: the average, the stop and the most he can lose; contracts sit behind Details', () => {
    const html = renderToStaticMarkup(
      <PlacedOutcome
        placed={placed()}
        readBack={null}
        averagePaise="34960680"
        preview={preview()}
      />,
    );
    expect(html).toContain('placed-filled');
    expect(html).toContain('₹3,49,607');
    expect(html).toContain('Your stop is in place at');
    expect(html).toContain('₹491');
    // The dollar average and the contract count are behind the Details line.
    const lead = html.split('<details')[0];
    expect(lead).not.toContain('$3884.52');
    expect(lead).not.toContain('contract');
    expect(html).toContain('49 contracts at $3884.52 average');
  });

  it('shows one state for a resting limit: the stop is attached when it fills', () => {
    const html = renderToStaticMarkup(
      <PlacedOutcome
        placed={placed({ filledContracts: 0, averageEntry: null })}
        readBack={null}
        averagePaise={null}
        preview={preview({ orderType: 'limit', rests: true })}
      />,
    );
    expect(html).toContain('placed-resting');
    expect(html).toContain('waiting for its price');
    expect(html).toContain('attached when it fills');
    expect(html).not.toContain('placed with its stop');
    expect(html).not.toContain('not confirmed');
  });

  it('follows the api’s stop_status when it sends one', () => {
    const resting = renderToStaticMarkup(
      <PlacedOutcome
        placed={placed({ stopStatus: 'after_fill' })}
        readBack={null}
        averagePaise={null}
        preview={preview()}
      />,
    );
    expect(resting).toContain('placed-resting');
    const row = (over: Partial<PlacedView>) =>
      renderToStaticMarkup(
        <PlacedOutcome
          placed={placed(over)}
          readBack={null}
          averagePaise={null}
          preview={preview()}
        />,
      );
    expect(row({ stopStatus: 'in_place' })).toContain('Your stop is in place');
    expect(row({ stopStatus: 'not_confirmed', protected: false })).toContain(
      'Your stop is not confirmed yet',
    );
  });
});

describe('fees', () => {
  it('adds the fee rows as the whole rupees each is shown at', () => {
    const rows = [
      { key: 'Entry fee', paise: '171' },
      { key: 'Exit fee at the stop', paise: '171' },
      { key: 'GST on fees', paise: '62' },
    ];
    // ₹2 + ₹2 + ₹1, the same three numbers the details list.
    expect(feesWithGst(rows as never)).toBe('500');
    expect(feesWithGst(rows.slice(0, 2) as never)).toBeUndefined();
  });
});

describe('URLs', () => {
  it('knows oil by its plain name', () => {
    expect(instrumentAlias('oil')).toBe('crude');
    expect(instrumentAlias('nothing')).toBeUndefined();
  });
});

describe('launch-day fixes', () => {
  it('after the slide, a sheet says the trade is open and offers Positions first (U16)', () => {
    const html = renderToStaticMarkup(
      <PlacedSheet placed={placed()} preview={preview()} onClose={() => undefined} />,
    );
    expect(html).toContain('Your trade is open');
    expect(html).toContain('Gold, up');
    expect(html).toContain('₹491');
    expect(html.indexOf('See it in Positions')).toBeLessThan(html.indexOf('Place another trade'));
  });

  it('sends a half-finished setup back to /access only on a step the api named (U15)', () => {
    expect(setupLeftHalfway({ nextStep: 'terms' })).toBe(true);
    expect(setupLeftHalfway({ nextStep: 'notice' })).toBe(true);
    expect(setupLeftHalfway({ nextStep: 'done' })).toBe(false);
    expect(setupLeftHalfway({ nextStep: null })).toBe(false);
  });
});
