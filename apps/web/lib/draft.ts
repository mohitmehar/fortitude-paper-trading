/**
 * A trade draft carried in the URL, so the chart and the ticket hand the same
 * thing to the card.
 *
 * The draft holds prices and the rupees he accepts losing, never a computed
 * figure: the card asks the engine for those. A malformed draft returns null
 * rather than a half-filled one, because a card built from a guess is worse
 * than no card.
 */

import type { TradeDraft } from '@/components/trade-card-flow';
import type { OrderFlag, OrderType, Tif } from './contracts';
import { findInstrument, MAX_LEVERAGE } from './instruments';

type Query = Record<string, string | string[] | undefined>;

function one(query: Query, key: string): string | undefined {
  const value = query[key];
  if (typeof value === 'string') return value === '' ? undefined : value;
  return undefined;
}

const ORDER_TYPES: readonly OrderType[] = ['market', 'limit', 'stop_limit'];
const TIFS: readonly Tif[] = ['GTC', 'IOC', 'FOK'];
const FLAGS: readonly OrderFlag[] = ['post_only', 'reduce_only'];

const DECIMAL = /^\d+(?:\.\d+)?$/;

/** Rule 2: a whole level from 1x to 5x. Anything unreadable is the 3x default. */
export function clampLeverage(level: number): number {
  if (!Number.isFinite(level)) return 3;
  return Math.min(Math.max(Math.round(level), 1), MAX_LEVERAGE);
}

export function parseDraft(query: Query): TradeDraft | null {
  const instrument = one(query, 'instrument');
  const stop = one(query, 'stop');
  const maxLoss = one(query, 'max_loss');
  if (instrument === undefined || findInstrument(instrument) === undefined) return null;
  // Rule 2: no position without a stop. A draft without one is not a draft.
  if (stop === undefined || !DECIMAL.test(stop)) return null;
  if (maxLoss === undefined || !/^\d+$/.test(maxLoss)) return null;

  const entry = one(query, 'entry');
  const target = one(query, 'target');
  const leverage = Number(one(query, 'leverage') ?? '3');
  const orderType = ORDER_TYPES.find((t) => t === one(query, 'order_type')) ?? 'market';
  const tif = TIFS.find((t) => t === one(query, 'tif'));
  const flags = (one(query, 'flags') ?? '')
    .split(',')
    .map((f) => FLAGS.find((known) => known === f))
    .filter((f): f is OrderFlag => f !== undefined);
  const from = one(query, 'from');
  const marginMode = one(query, 'margin_mode') === 'cross' ? 'cross' : undefined;

  return {
    instrument,
    side: one(query, 'side') === 'sell' ? 'sell' : 'buy',
    maxLossPaise: maxLoss,
    entry: entry !== undefined && DECIMAL.test(entry) ? entry : undefined,
    stop,
    target: target !== undefined && DECIMAL.test(target) ? target : undefined,
    // Rule 2 again: never above 5x, whatever the URL says.
    leverage: Number.isInteger(leverage) ? clampLeverage(leverage) : 3,
    marginMode,
    orderType,
    tif,
    flags: flags.length > 0 ? flags : undefined,
    from: from === 'chart' || from === 'ticket' || from === 'chat' ? from : 'manual',
  };
}

/** The query string the chart and the ticket build to reach the card. */
export function draftToQuery(draft: TradeDraft): string {
  const params = new URLSearchParams({
    instrument: draft.instrument,
    side: draft.side,
    max_loss: draft.maxLossPaise,
    stop: draft.stop,
    leverage: String(clampLeverage(draft.leverage)),
    order_type: draft.orderType,
    from: draft.from,
  });
  if (draft.marginMode === 'cross') params.set('margin_mode', 'cross');
  if (draft.entry !== undefined) params.set('entry', draft.entry);
  if (draft.target !== undefined) params.set('target', draft.target);
  if (draft.tif !== undefined) params.set('tif', draft.tif);
  if (draft.flags !== undefined && draft.flags.length > 0) {
    params.set('flags', draft.flags.join(','));
  }
  return params.toString();
}
