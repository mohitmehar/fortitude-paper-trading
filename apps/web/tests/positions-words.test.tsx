import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';

import { LivePositions } from '../components/live-positions';
import { furtherFromPrice } from '../components/position-actions';
import { WhyTrace, tradeDirection } from '../components/trust/why-trace';
import { plainAlertBody, plainAlertTitle, plainHeldNote } from '../lib/alert-words';
import type { OrderRow, PositionRow } from '../lib/api/decode/trade';
import { orderStatement, plainName } from '../lib/order-words';
import { plainPaused } from '../lib/paused-copy';
import { priceToPaise, rupeesToPrice } from '../lib/server/prices';
import { rupeeTextToPaise } from '../lib/server/stop-rupees';
import {
  parseCardLine,
  parseFill,
  parseOrderLines,
  stepLine,
  wholeRupeesIn,
} from '../lib/why-words';
import type { WhyResponse } from '../lib/wire/trust';

vi.mock('next/navigation', () => ({ useRouter: () => ({ refresh: () => undefined }) }));

/**
 * Positions, STOP, Why, Alerts and Orders in plain words and in rupees
 * (persona findings PH-4, PH-9, PH-13, HV-9, IN-6, IN-9, IN-10, RU-10, RU-13).
 */

const POSITION: PositionRow = {
  symbol: 'XAUTUSD',
  displayName: 'Gold',
  side: 'buy',
  contracts: 30,
  averageEntry: '3884.52',
  mark: '3884.5',
  markAgeSeconds: 1,
  unrealisedPaise: '-4',
  realisedPaise: '0',
  leverage: 2,
  marginPaise: '524411',
  liquidationPrice: '1961',
  marginMode: 'isolated',
  stopPrice: '3666.67',
  targetPrice: '4098',
  protected: true,
  openedAt: '2026-11-19T01:51:28Z',
  lossAtStopPaise: '59100',
  distanceToStopPaise: '58815',
  gainAtTargetPaise: '120000',
};

describe('rupee prices at the api’s rate', () => {
  const MARK = '3850';
  const MARK_PAISE = '34650000';
  it('turns a dollar price into rupees a unit and back to the same price', () => {
    const paise = priceToPaise('3800', MARK, MARK_PAISE);
    expect(paise).toBe('34200000');
    expect(rupeesToPrice(BigInt(paise!), MARK, MARK_PAISE, '0.01')).toBe('3800');
  });
  it('refuses without a rate', () => {
    expect(priceToPaise('3800', MARK, '0')).toBeNull();
    expect(priceToPaise('x', MARK, MARK_PAISE)).toBeNull();
  });
  it('reads a typed rupee price, with Indian commas, and nothing else', () => {
    expect(rupeeTextToPaise('3,49,600')).toBe('34960000');
    expect(rupeeTextToPaise('₹ 349600.5')).toBe('34960050');
    expect(rupeeTextToPaise('')).toBeNull();
    expect(rupeeTextToPaise('0')).toBeNull();
    expect(rupeeTextToPaise('-5')).toBeNull();
  });
});

describe('Move stop warns when a stop goes further from the price', () => {
  it('knows which side is further, for an up trade and a down trade', () => {
    expect(furtherFromPrice('3,30,000', '34000020', 'up')).toBe(true);
    expect(furtherFromPrice('3,50,000', '34000020', 'up')).toBe(false);
    expect(furtherFromPrice('4,400', '430000', 'down')).toBe(true);
  });
  it('treats the unchanged field as no move', () => {
    expect(furtherFromPrice('3,40,000', '34000020', 'up')).toBe(false);
  });
});

describe('the positions row, in rupees', () => {
  const html = renderToStaticMarkup(
    <LivePositions
      positions={[POSITION]}
      orders={[]}
      rupees={{
        XAUTUSD: { entry: '34960680', mark: '34960550', stop: '33000030', target: '36882000' },
      }}
    />,
  );
  it('labels stop, target, in and now with rupee prices', () => {
    expect(html).toContain('Stop <span class="num whitespace-nowrap">₹3,30,000</span>');
    expect(html).toContain('Target <span class="num whitespace-nowrap">₹3,68,820</span>');
    expect(html).toContain('₹3,49,607');
    expect(html).toContain('₹3,49,606');
  });
  it('says what the target would make, when the api sends it, and not otherwise', () => {
    expect(html).toContain('Could make');
    const none = renderToStaticMarkup(
      <LivePositions positions={[{ ...POSITION, gainAtTargetPaise: null }]} orders={[]} />,
    );
    expect(none).not.toContain('Could make');
  });
  it('never shows a negative zero, and no betting words', () => {
    expect(html).not.toContain('-₹0');
    expect(html).not.toMatch(/betting/i);
    expect(html).toContain('Gains if Gold goes up');
  });
});

describe('orders in plain statements', () => {
  const o = (role: string, state: string, filled = 0, size = 50) => ({
    role,
    state,
    filledContracts: filled,
    sizeContracts: size,
  });
  it('says one plain thing about each order', () => {
    expect(orderStatement(o('target', 'sent'))).toBe('Target order waiting');
    expect(orderStatement(o('stop', 'sent'))).toBe('Stop is in place');
    expect(orderStatement(o('entry', 'protected', 50))).toBe('Entry filled');
    expect(orderStatement(o('entry', 'partly_filled', 12, 30))).toBe(
      'Entry partly filled: 12 of 30',
    );
    expect(orderStatement(o('close', 'filled', 50))).toBe('Closed');
  });
  it('drops the fund note from a name', () => {
    expect(plainName('Silver (tracks the SLV silver fund)')).toBe('Silver');
    expect(plainName('Gold')).toBe('Gold');
  });
  it('gives a sell to close an up trade as up', () => {
    expect(tradeDirection({ role: 'close', side: 'sell' })).toBe('up');
    expect(tradeDirection({ role: 'entry', side: 'sell' })).toBe('down');
  });
});

describe('the Why page in plain words', () => {
  it('reads fills, cards, steps and orders from the api’s sentences', () => {
    expect(parseFill('FT-1119-0024: 30 at 3884.52, taker, fee ₹1.05')).toEqual({
      orderId: 'FT-1119-0024',
      contracts: 30,
      price: '3884.52',
      fee: '₹1.05',
    });
    expect(
      parseCardLine('The card showed long Gold; the most you could lose was ₹291.00.'),
    ).toEqual({
      direction: 'up',
      name: 'Gold',
      loss: '₹291.00',
    });
    expect(stepLine('filled', 'venue')).toBe('Filled by the market');
    const parsed = parseOrderLines([
      'FT-1: entry, limit',
      '  19 Nov 01:51: sent (card)',
      'A nudge was shown: late_night.',
    ]);
    expect(parsed?.groups[0]?.steps).toHaveLength(1);
    expect(parsed?.rest).toEqual(['A nudge was shown: late_night.']);
  });
  it('rounds rupees to whole ones, a loss up', () => {
    expect(wholeRupeesIn('Final result: -₹2.06.')).toBe('Final result: −\u2060₹2.');
    expect(wholeRupeesIn('₹291.01', true)).toBe('₹292');
    expect(wholeRupeesIn('-₹0.40')).toBe('₹0');
  });

  const trace = (extra: Partial<WhyResponse> = {}): WhyResponse =>
    ({
      orderId: 'FT-1119-0024',
      causeRecorded: true,
      mode: 'manual',
      resultPaise: '0',
      stopMoves: [],
      sections: [
        { title: 'Cause', lines: ['You placed this with a tap.'] },
        {
          title: 'Card',
          lines: ['The card showed long Gold; the most you could lose was ₹291.00.'],
        },
        { title: 'Approval', lines: ['You approved it at 19 Nov 01:51.'] },
        {
          title: 'Risk checks',
          lines: ['Check 0: passed. (card build)', 'Check 1: passed. (card build)'],
        },
        {
          title: 'Orders and states',
          lines: [
            'FT-1119-0024: entry, limit',
            '  19 Nov 01:51: filled (venue)',
            'A nudge was shown: late_night.',
          ],
        },
        { title: 'Fills and costs', lines: ['FT-1119-0024: 30 at 3884.52, taker, fee ₹1.05'] },
        { title: 'Result', lines: ['Open, protected', 'Result so far: ₹0.00.'] },
      ],
      ...extra,
    }) as WhyResponse;

  const order: OrderRow = {
    orderId: 'FT-1119-0024',
    symbol: 'XAUTUSD',
    displayName: 'Gold',
    role: 'entry',
    side: 'buy',
    orderType: 'limit',
    sizeContracts: 30,
    filledContracts: 30,
    limitPrice: null,
    stopPrice: null,
    state: 'protected',
    stateReason: null,
    createdAt: '2026-11-18T20:21:00Z',
  };

  it('has no code, dollar price or jargon on the page', () => {
    const html = renderToStaticMarkup(
      <WhyTrace
        trace={trace()}
        order={order}
        orders={[order]}
        rate={{ mark: '3884.50555332', markPaise: '34960550' }}
      />,
    );
    for (const raw of ['late_night', 'taker', '(venue)', 'filled (', '3884.52', ', limit']) {
      expect(html).not.toContain(raw);
    }
    expect(html).toContain('the late-night note');
    expect(html).toContain('Filled by the market');
    expect(html).toContain('19 Nov, 1:51 am');
    expect(html).toContain('₹3,49,607');
  });

  it('shows the cause the api sends for a close, and hides "Open the trade" on a closed trade', () => {
    const close: OrderRow = { ...order, orderId: 'FT-1119-0026-C', role: 'close', side: 'sell' };
    const html = renderToStaticMarkup(
      <WhyTrace
        trace={trace({
          causeRecorded: true,
          sections: [
            { title: 'Cause', lines: ['You closed this yourself at 1:51.'] },
            { title: 'Result', lines: ['Final result: -₹2.06.'] },
          ],
          resultPaise: '-206',
        })}
        order={close}
      />,
    );
    expect(html).toContain('You closed this yourself at 1:51.');
    expect(html).not.toContain('was not recorded');
    expect(html).not.toContain('Open the trade');
    expect(html).toContain('Gold, up');
  });

  it('never makes the page wider than the phone', () => {
    const html = renderToStaticMarkup(<WhyTrace trace={trace()} order={order} />);
    expect(html).toContain('min-w-0');
  });
});

describe('alerts in plain words', () => {
  it('says a fill the way a trader would', () => {
    expect(plainAlertTitle('Gold long filled')).toBe('Your Gold buy was filled');
    expect(plainAlertTitle('Silver (tracks the SLV silver fund) short filled')).toBe(
      'Your Silver sell was filled',
    );
    expect(plainAlertBody('Gold long, protected by your stop at ₹6,080.')).toBe(
      'Gold up, protected by your stop at ₹6,080.',
    );
  });
  it('fixes "1 alerts" and a missing full stop', () => {
    expect(plainHeldNote('1 alerts held during quiet hours')).toBe(
      '1 alert held during quiet hours.',
    );
  });
});

describe('the paused sentence for a manual trader', () => {
  it('points at the STOP page, not at a strategy', () => {
    expect(plainPaused('Everything is stopped. Resume a strategy to trade again.')).toBe(
      'Trading is paused. Resume on the STOP page.',
    );
    expect(plainPaused('Something else.')).toBe('Something else.');
  });
});
