import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';

import { CloseResult } from '../components/close-result';
import { ClosedTrades } from '../components/closed-trades';
import { decodeClosedTrades, resultByCloseOrder } from '../lib/api/decode/closed';
import { decodeStopMoved, decodeStopPreview, ifStopHitsPaise } from '../lib/api/decode/exits';
import { decodeFirstName } from '../lib/api/decode/home';

/**
 * Closed trades come from the server now (`GET /v1/trades/closed`), not from
 * this browser's storage: the decoder fails closed, the result is the api's
 * `net_paise` untouched, and /orders' column is matched on the closing order.
 */

const ROW = {
  trade_id: '6f1c0000-0000-4000-8000-000000000001',
  order_id: 'FT-1119-0001',
  close_order_id: 'FT-1119-0001-S',
  symbol: 'SLVONUSD',
  display_name: 'Silver',
  note: 'Tracks the SLV silver fund',
  direction: 'long',
  opened_at: '2026-11-19T03:00:00Z',
  closed_at: '2026-11-19T04:00:00Z',
  contracts: 3,
  fees_paise: 300,
  gst_paise: 54,
  funding_paise: 100,
  gross_paise: -58_000,
  net_paise: -58_454,
  closed_by: 'stop_hit',
  why_closed: 'Its stop was hit.',
};

const BODY = {
  trades: [ROW],
  today: { day_start: '2026-11-19T00:00:00Z', result_paise: -58_454, trades: 1 },
};

describe('GET /v1/trades/closed', () => {
  it('reads the api figures as they are', () => {
    const closed = decodeClosedTrades(BODY);
    expect(closed).not.toBeNull();
    const [t] = closed!.trades;
    expect(t.netPaise).toBe(-58_454);
    expect(t.costsPaise).toBe(454);
    expect(t.name).toBe('Silver');
    expect(t.direction).toBe('up');
    expect(t.whyClosed).toBe('Its stop was hit.');
    expect(closed!.today.resultPaise).toBe(-58_454);
  });

  it('fails closed on a body it does not know, and drops a row it cannot read', () => {
    expect(decodeClosedTrades(null)).toBeNull();
    expect(decodeClosedTrades({ trades: [] })).toBeNull();
    expect(decodeClosedTrades({ ...BODY, today: { ...BODY.today, result_paise: 1.5 } })).toBeNull();
    const bad = decodeClosedTrades({ ...BODY, trades: [ROW, { ...ROW, net_paise: '9' }] });
    expect(bad!.trades).toHaveLength(1);
    expect(
      decodeClosedTrades({ ...BODY, trades: [{ ...ROW, closed_by: 'magic' }] })!.trades,
    ).toEqual([]);
  });

  it('matches /orders on the order that closed the trade', () => {
    const map = resultByCloseOrder(decodeClosedTrades(BODY)!);
    expect(map.get('FT-1119-0001-S')).toBe(-58_454);
    expect(map.has('FT-1119-0001')).toBe(false);
    const html = renderToStaticMarkup(<CloseResult paise={map.get('FT-1119-0001-S')} />);
    expect(html).toContain('585');
    expect(renderToStaticMarkup(<CloseResult paise={undefined} />)).toBe('');
  });

  it('draws the Closed list from the server rows, with why each closed', () => {
    const trades = decodeClosedTrades(BODY)!.trades;
    const html = renderToStaticMarkup(<ClosedTrades part="history" trades={trades} />);
    expect(html).toContain('Silver, up');
    expect(html).toContain('Its stop was hit.');
    expect(html).toContain('/orders/FT-1119-0001/why');
    expect(html).not.toContain('this device');
    expect(renderToStaticMarkup(<ClosedTrades part="history" trades={null} />)).toBe('');
  });
});

describe('the stop preview and the move reply', () => {
  it('reads the verdict and the refusal sentence', () => {
    const refused = decodeStopPreview({
      loss_at_stop_paise: -390_000,
      at_risk_paise: 391_000,
      allowed: false,
      message: 'That stop would risk ₹3,910 on this trade; your limit is ₹500.',
    });
    expect(refused).toEqual({
      lossAtStopPaise: -390_000,
      atRiskPaise: 391_000,
      allowed: false,
      message: 'That stop would risk ₹3,910 on this trade; your limit is ₹500.',
    });
    const ok = decodeStopPreview({ loss_at_stop_paise: -1, at_risk_paise: 2, allowed: true });
    expect(ok?.allowed).toBe(true);
    expect(ok?.message).toBeNull();
  });

  it('says "if the stop hits" with the rupees at risk, the Positions figure', () => {
    expect(ifStopHitsPaise({ atRiskPaise: 50_000, lossAtStopPaise: -48_000 })).toBe(-50_000);
    expect(ifStopHitsPaise({ atRiskPaise: -12_000, lossAtStopPaise: 13_000 })).toBe(12_000);
    expect(ifStopHitsPaise({ atRiskPaise: null, lossAtStopPaise: -48_000 })).toBe(-48_000);
    const moved = decodeStopMoved({
      order_id: 'FT-1124-0005-S',
      stop_price: '1985',
      direction: 'widened',
      loss_at_stop_paise: -45_000,
      previous_loss_at_stop_paise: -30_000,
      at_risk_paise: 46_000,
      previous_at_risk_paise: 31_000,
      message: 'Stop moved further from the price.',
    });
    expect(moved?.atRiskPaise).toBe(46_000);
    expect(moved?.previousAtRiskPaise).toBe(31_000);
  });
});

describe('the greeting', () => {
  it('reads the first name /v1/me sends', () => {
    expect(decodeFirstName({ first_name: 'Ravi' })).toBe('Ravi');
    expect(decodeFirstName({ email: 'ravi@example.com' })).toBeNull();
  });
});
