import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';

import { LivePositions } from '../components/live-positions';
import { PositionActions } from '../components/position-actions';
import {
  decodeClosedOne,
  decodeCloseOnePreview,
  decodeEntryCancelled,
  decodeStopMoved,
} from '../lib/api/decode/exits';
import type { OrderRow, PositionRow } from '../lib/api/decode/trade';

// No app router in a static render; the screen only ever asks it to refresh.
vi.mock('next/navigation', () => ({ useRouter: () => ({ refresh: () => undefined }) }));

/**
 * S25's exits: the decoders fail closed, and the live screen offers Close,
 * Edit stop and Cancel entry - and never a way to remove a stop.
 *
 * Every wire body here is the api's own shape (`schemas_trade.py`), so a
 * renamed field fails here instead of rendering `undefined` at someone.
 */

const PREVIEW = {
  symbol: 'XAUUSD',
  display_name: 'Gold',
  result_paise: -125050,
  price_age_seconds: 2,
  stale: false,
  message: 'Closing now would give you −₹1,250.50.',
  details: [
    { key: 'Contracts', value: '3', paise: null },
    { key: 'Closing price', value: '$2000', paise: null },
  ],
};

describe('the exit decoders', () => {
  it('reads a preview, including a figure that is honestly unknown', () => {
    expect(decodeCloseOnePreview(PREVIEW)?.resultPaise).toBe(-125050);
    const none = decodeCloseOnePreview({ ...PREVIEW, result_paise: null });
    expect(none?.resultPaise).toBeNull();
  });

  it('refuses a preview whose figure is not whole paise', () => {
    expect(decodeCloseOnePreview({ ...PREVIEW, result_paise: -1250.5 })).toBeNull();
    expect(decodeCloseOnePreview({ ...PREVIEW, result_paise: '-125050' })).toBeNull();
    expect(decodeCloseOnePreview({ ...PREVIEW, stale: 'no' })).toBeNull();
    expect(decodeCloseOnePreview({ ...PREVIEW, message: '' })).toBeNull();
  });

  it('reads a close only when the server says what it did', () => {
    const done = {
      order_id: 'FT-1124-0007-C',
      result_paise: -125050,
      still_open: 0,
      message: 'Closed.',
    };
    expect(decodeClosedOne(done)?.orderId).toBe('FT-1124-0007-C');
    expect(decodeClosedOne({ ...done, order_id: undefined })).toBeNull();
    expect(decodeClosedOne({ ...done, result_paise: null })).toBeNull();
  });

  it('reads a stop move and refuses one with no price', () => {
    const moved = {
      order_id: 'FT-1124-0005-S',
      stop_price: '1995',
      direction: 'widened',
      loss_at_stop_paise: -450000,
      message: 'Stop moved further from the price.',
    };
    expect(decodeStopMoved(moved)?.direction).toBe('widened');
    expect(decodeStopMoved({ ...moved, stop_price: null })).toBeNull();
    expect(decodeStopMoved({ ...moved, stop_price: '' })).toBeNull();
    expect(decodeStopMoved({ ...moved, direction: 'removed' })).toBeNull();
  });

  it('reads a cancel', () => {
    const body = { order_id: 'FT-1124-0004-E', filled_contracts: 0, message: 'Cancelled.' };
    expect(decodeEntryCancelled(body)?.filledContracts).toBe(0);
    expect(decodeEntryCancelled({ ...body, filled_contracts: -0.5 })).toBeNull();
  });
});

const POSITION: PositionRow = {
  symbol: 'XAUUSD',
  displayName: 'Gold',
  side: 'buy',
  contracts: 3,
  averageEntry: '2000.5',
  mark: '2000.25',
  markAgeSeconds: 45,
  unrealisedPaise: '-12500',
  realisedPaise: '0',
  leverage: 5,
  marginPaise: '1000000',
  liquidationPrice: '1610',
  marginMode: 'isolated',
  stopPrice: '1990',
  targetPrice: '2021',
  protected: true,
  openedAt: '2026-11-24T09:30:00Z',
  lossAtStopPaise: '50000',
  distanceToStopPaise: '4000',
};

const ENTRY: OrderRow = {
  orderId: 'FT-1124-0004-E',
  symbol: 'XAGUSD',
  displayName: 'Silver',
  role: 'entry',
  side: 'buy',
  orderType: 'limit',
  sizeContracts: 3,
  filledContracts: 0,
  limitPrice: '30',
  stopPrice: null,
  state: 'sent',
  stateReason: null,
  createdAt: '2026-11-24T09:30:00Z',
};

describe('the live positions screen', () => {
  it('offers Close and Move stop on an open trade, even when its price is old', () => {
    const html = renderToStaticMarkup(<LivePositions positions={[POSITION]} orders={[]} />);
    expect(html).toContain('>Close<');
    expect(html).toContain('>Move stop<');
    // Rule 11: the old price is said, and the Close button is not disabled for it.
    expect(html).toContain('more than 30 seconds old');
    expect(html).not.toContain('disabled=""');
  });

  it('has no control that removes a stop', () => {
    const html = renderToStaticMarkup(<LivePositions positions={[POSITION]} orders={[]} />);
    expect(html.toLowerCase()).not.toMatch(/remove (the )?stop|delete (the )?stop|no stop/);
  });

  it('offers Cancel entry on a waiting entry and nowhere else', () => {
    const filled = { ...ENTRY, orderId: 'FT-1124-0003-E', state: 'protected' };
    const stop = { ...ENTRY, orderId: 'FT-1124-0003-S', role: 'stop', state: 'sent' };
    const html = renderToStaticMarkup(
      <LivePositions positions={[]} orders={[ENTRY, filled, stop]} />,
    );
    expect(html.match(/Cancel entry/g)?.length).toBe(1);
  });

  it('says the rupees at the stop from the server, as a loss', () => {
    const html = renderToStaticMarkup(<LivePositions positions={[POSITION]} orders={[]} />);
    expect(html).toContain('Can lose');
    expect(html).toContain('−₹500');
  });

  it('says a stop past the entry keeps a gain, and never "can lose"', () => {
    const locked = { ...POSITION, lossAtStopPaise: '-12000' };
    const html = renderToStaticMarkup(<LivePositions positions={[locked]} orders={[]} />);
    expect(html).toContain('stop keeps');
    expect(html).toContain('+₹120');
    expect(html).not.toContain('Can lose');
  });

  it('shows the account total if every stop hit, from the server', () => {
    const html = renderToStaticMarkup(
      <LivePositions
        positions={[POSITION]}
        orders={[]}
        risk={{ atRiskIfAllStopsHitPaise: '112000' }}
      />,
    );
    expect(html).toContain('If every stop hit');
    expect(html).toContain('−₹1,120');
  });

  it('notes a trade close to its stop with the server distance', () => {
    // Mark at the stop's end of the line: 1990 stop, 2021 target, mark 1992.
    const near = { ...POSITION, mark: '1992', markAgeSeconds: 1, distanceToStopPaise: '4000' };
    const html = renderToStaticMarkup(<LivePositions positions={[near]} orders={[]} />);
    expect(html).toContain('more against you and your stop closes it');
    expect(html).toContain('₹40');
    expect(html).toContain('Leave it');
  });

  it('carries no slide: closing is a two-step button on a push-reachable screen', () => {
    const html = renderToStaticMarkup(<LivePositions positions={[POSITION]} orders={[]} />);
    expect(html.toLowerCase()).not.toContain('slide');
  });

  it('mounts the actions without a network', () => {
    const never = () => new Promise<never>(() => undefined);
    const html = renderToStaticMarkup(
      <PositionActions
        symbol="XAUUSD"
        displayName="Gold"
        stopPrice="1990"
        actions={{ previewClose: never, closePosition: never, moveStop: never, cancelEntry: never }}
      />,
    );
    expect(html).toContain('Move stop');
  });
});
