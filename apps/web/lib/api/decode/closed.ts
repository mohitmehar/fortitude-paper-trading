/**
 * `GET /v1/trades/closed`, decoded without trust: his closed trades and today's result.
 *
 * Every rupee figure is the api's `net_paise` (its one result formula) and
 * every "why it closed" line is the api's `why_closed` sentence; nothing is
 * worked out here. A row that is not exactly the shape the api sends is left
 * out rather than shown half-read, and a body that is not the shape decodes to
 * `null`, so the screen says it cannot tell rather than showing an empty list.
 */

type Rec = Record<string, unknown>;

function rec(value: unknown): Rec | null {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Rec)
    : null;
}

function whole(value: unknown): number | null {
  return typeof value === 'number' && Number.isSafeInteger(value) ? value : null;
}

function text(value: unknown): string | null {
  return typeof value === 'string' && value !== '' ? value : null;
}

function when(value: unknown): string | null {
  return typeof value === 'string' && Number.isFinite(Date.parse(value)) ? value : null;
}

export type ClosedBy =
  | 'own_tap'
  | 'close_all'
  | 'stop_hit'
  | 'target_hit'
  | 'strategy_exit'
  | 'forced_close'
  | 'reset'
  | 'other';

const CLOSED_BY = new Set<ClosedBy>([
  'own_tap',
  'close_all',
  'stop_hit',
  'target_hit',
  'strategy_exit',
  'forced_close',
  'reset',
  'other',
]);

export type ClosedTrade = {
  tradeId: string;
  /** The entry order's id: its why page. */
  orderId: string;
  /** The order whose fill closed it, when the api knows it. */
  closeOrderId: string | null;
  symbol: string;
  /** The short name, "Silver". */
  name: string;
  /** `up` for a buy, `down` for a sell. */
  direction: 'up' | 'down';
  openedAt: string;
  closedAt: string;
  /** The api's net result, integer paise. Negative is a loss. */
  netPaise: number;
  /** Fees with their GST, and funding: integer paise, for a details line. */
  costsPaise: number;
  closedBy: ClosedBy;
  /** The api's own sentence: "Its stop was hit." */
  whyClosed: string;
};

export type ClosedTrades = {
  trades: ClosedTrade[];
  today: { dayStart: string; resultPaise: number; trades: number };
};

function decodeTrade(value: unknown): ClosedTrade | null {
  const r = rec(value);
  if (r === null) return null;
  const tradeId = text(r.trade_id);
  const orderId = typeof r.order_id === 'string' ? r.order_id : null;
  const symbol = text(r.symbol);
  const name = text(r.display_name);
  const openedAt = when(r.opened_at);
  const closedAt = when(r.closed_at);
  const net = whole(r.net_paise);
  const fees = whole(r.fees_paise);
  const gst = whole(r.gst_paise);
  const funding = whole(r.funding_paise);
  const why = text(r.why_closed);
  const by = r.closed_by;
  if (
    tradeId === null ||
    orderId === null ||
    symbol === null ||
    name === null ||
    openedAt === null ||
    closedAt === null ||
    net === null ||
    fees === null ||
    gst === null ||
    funding === null ||
    why === null ||
    (r.direction !== 'long' && r.direction !== 'short') ||
    typeof by !== 'string' ||
    !CLOSED_BY.has(by as ClosedBy)
  ) {
    return null;
  }
  const close = r.close_order_id;
  return {
    tradeId,
    orderId,
    closeOrderId: typeof close === 'string' && close !== '' ? close : null,
    symbol,
    name,
    direction: r.direction === 'long' ? 'up' : 'down',
    openedAt,
    closedAt,
    netPaise: net,
    costsPaise: fees + gst + funding,
    closedBy: by as ClosedBy,
    whyClosed: why,
  };
}

export function decodeClosedTrades(body: unknown): ClosedTrades | null {
  const b = rec(body);
  const today = rec(b?.today);
  if (b === null || today === null || !Array.isArray(b.trades)) return null;
  const dayStart = when(today.day_start);
  const resultPaise = whole(today.result_paise);
  const count = whole(today.trades);
  if (dayStart === null || resultPaise === null || count === null) return null;
  return {
    trades: b.trades.flatMap((t) => {
      const row = decodeTrade(t);
      return row === null ? [] : [row];
    }),
    today: { dayStart, resultPaise, trades: count },
  };
}

/** The api's result for each order that closed a trade, by that order's id: /orders' rupee column. */
export function resultByCloseOrder(closed: ClosedTrades): Map<string, number> {
  const out = new Map<string, number>();
  for (const t of closed.trades) if (t.closeOrderId !== null) out.set(t.closeOrderId, t.netPaise);
  return out;
}
