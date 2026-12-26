/**
 * The trade routes' answers, decoded without trust.
 *
 * `services/api/fortitude_api/schemas_trade.py` is the contract. Every function
 * here returns `null` for anything that is not exactly that shape, and a caller
 * turns `null` into "not known" - never into a number. Money is integer paise
 * (a whole JSON number that is a safe integer, carried on as a string); prices
 * are decimal strings and stay strings. Nothing is parsed as a float.
 */

import { usdIn } from '../../usd';
import type { MarginMode, MarginModeOption, RiskCheck, Side } from '../../contracts';

const DECIMAL = /^-?\d+(?:\.\d+)?$/;
const PRICE = /^\d+(?:\.\d+)?$/;

type Rec = Record<string, unknown>;

function rec(value: unknown): Rec | null {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Rec)
    : null;
}

function text(value: unknown): string | null {
  return typeof value === 'string' && value !== '' ? value : null;
}

function price(value: unknown): string | null {
  return typeof value === 'string' && PRICE.test(value) ? value : null;
}

function whole(value: unknown): number | null {
  return typeof value === 'number' && Number.isSafeInteger(value) ? value : null;
}

/** Integer paise as the string every figure on screen travels as. */
function paise(value: unknown): string | null {
  const n = whole(value);
  return n === null ? null : String(n);
}

function mode(value: unknown): MarginMode | null {
  return value === 'isolated' || value === 'cross' ? value : null;
}

/** True when a string is a plain decimal. Exported for the proxy's own checks. */
export function isDecimal(value: unknown): value is string {
  return typeof value === 'string' && DECIMAL.test(value);
}

/** A side word as the api spells it, in the words this app uses. */
export function sideFromApi(value: unknown): Side | null {
  return value === 'long' ? 'buy' : value === 'short' ? 'sell' : null;
}

export function sideToApi(side: Side): 'long' | 'short' {
  return side === 'buy' ? 'long' : 'short';
}

/**
 * A percentage with one decimal, **cut down, never rounded up**: "a forced
 * close sits 24.5% away" must not read further away than it is. Pure string
 * work, so no float ever touches it.
 */
export function percentOneDecimal(value: string): string | null {
  const match = /^(\d+)(?:\.(\d))?/.exec(value);
  if (match === null || value.startsWith('-')) return null;
  return `${match[1]}.${match[2] ?? '0'}`;
}

// ---------------------------------------------------------------------------
// Instruments
// ---------------------------------------------------------------------------

export interface InstrumentRow {
  symbol: string;
  displayName: string;
  tickSize: string;
  marketOpen: boolean;
  shutNote: string | null;
  mark: string | null;
  markAgeSeconds: number | null;
  /** The mark in rupees per unit, integer paise, from the api. Null when it sent none. */
  markPaise: string | null;
}

export function decodeInstruments(body: unknown): InstrumentRow[] | null {
  const list = rec(body)?.instruments;
  if (!Array.isArray(list)) return null;
  const rows: InstrumentRow[] = [];
  for (const item of list) {
    const r = rec(item);
    if (r === null) return null;
    const symbol = text(r.symbol);
    const displayName = text(r.display_name);
    const tickSize = price(r.tick_size);
    if (symbol === null || displayName === null || tickSize === null) return null;
    if (typeof r.market_open !== 'boolean') return null;
    const markAge = r.mark_age_seconds === null ? null : whole(r.mark_age_seconds);
    if (r.mark_age_seconds !== null && markAge === null) return null;
    const mark = r.mark === null ? null : price(r.mark);
    if (r.mark !== null && mark === null) return null;
    const markPaise =
      r.mark_paise === null || r.mark_paise === undefined ? null : paise(r.mark_paise);
    if (r.mark_paise !== null && r.mark_paise !== undefined && markPaise === null) return null;
    rows.push({
      symbol,
      displayName,
      tickSize,
      marketOpen: r.market_open,
      shutNote: typeof r.shut_note === 'string' ? r.shut_note : null,
      mark,
      markAgeSeconds: markAge,
      markPaise,
    });
  }
  return rows;
}

// ---------------------------------------------------------------------------
// Candles
// ---------------------------------------------------------------------------

export interface CandleRow {
  /** Seconds since the epoch, UTC. */
  time: number;
  open: string;
  high: string;
  low: string;
  close: string;
}

export function decodeCandles(body: unknown): CandleRow[] | null {
  const r = rec(body);
  if (r === null || !Array.isArray(r.candles)) return null;
  if (r.status !== 'ok' && r.status !== 'no_data') return null;
  const rows: CandleRow[] = [];
  for (const item of r.candles) {
    const c = rec(item);
    if (c === null) return null;
    const when = typeof c.time === 'string' ? Date.parse(c.time) : Number.NaN;
    const open = price(c.open);
    const high = price(c.high);
    const low = price(c.low);
    const close = price(c.close);
    if (Number.isNaN(when) || open === null || high === null || low === null || close === null) {
      return null;
    }
    rows.push({ time: Math.floor(when / 1000), open, high, low, close });
  }
  return rows;
}

// ---------------------------------------------------------------------------
// The card
// ---------------------------------------------------------------------------

export interface CardView {
  cardId: string | null;
  symbol: string;
  side: Side;
  title: string;
  contracts: string;
  leverage: number;
  marginMode: MarginMode;
  marginModes: MarginModeOption[];
  /** `limit` when he set the entry price; the api never sends anything else. */
  orderType: 'market' | 'limit';
  /** True when a limit waits for the price to come to it rather than filling now. */
  rests: boolean;
  /** The engine's sentence about a limit: fills now, or waits for its price. */
  entryNote: string | null;
  sameInBoth: string;
  maxLossPaise: string;
  requestedMaxLossPaise: string;
  nearestSize: boolean;
  targetGainPaise: string;
  fundingPerDayPaise: string;
  marginPaise: string;
  entry: string;
  stop: string;
  target: string | null;
  /** Entry, stop and target in rupees per unit, integer paise, at the card's rate. */
  entryPaise: string;
  stopPaise: string;
  targetPaise: string | null;
  liquidationPrice: string;
  safetyLine: string;
  gapWarning: string | null;
  why: string;
  checks: RiskCheck[];
  allowed: boolean;
  blockReason: string | null;
  details: { key: string; value?: string; paise?: string }[];
  expiresInSeconds: number;
}

function decodeChecks(value: unknown): RiskCheck[] | null {
  if (!Array.isArray(value)) return null;
  const out: RiskCheck[] = [];
  for (const item of value) {
    const c = rec(item);
    if (c === null) return null;
    const id = whole(c.id);
    const name = text(c.name);
    if (id === null || name === null) return null;
    if (typeof c.passed !== 'boolean' || typeof c.hard !== 'boolean') return null;
    out.push({
      id,
      name,
      passed: c.passed,
      hard: c.hard,
      reason: typeof c.reason === 'string' ? c.reason : undefined,
    });
  }
  return out;
}

function decodeModes(value: unknown): MarginModeOption[] | null {
  if (!Array.isArray(value) || value.length !== 2) return null;
  const out: MarginModeOption[] = [];
  for (const item of value) {
    const m = rec(item);
    if (m === null) return null;
    const which = mode(m.mode);
    const title = text(m.title);
    const summary = text(m.summary);
    const forced =
      typeof m.forced_close_pct === 'string' ? percentOneDecimal(m.forced_close_pct) : null;
    const cost = paise(m.forced_close_can_cost_paise);
    if (which === null || title === null || summary === null || forced === null || cost === null) {
      return null;
    }
    out.push({
      mode: which,
      title,
      summary,
      forcedClosePct: forced,
      forcedCloseCanCostPaise: cost,
    });
  }
  return out;
}

function decodeDetails(value: unknown): CardView['details'] | null {
  if (!Array.isArray(value)) return null;
  const out: CardView['details'] = [];
  for (const item of value) {
    const d = rec(item);
    if (d === null) return null;
    const key = text(d.key);
    if (key === null) return null;
    if (typeof d.value === 'string') {
      // Dollar prices come with the engine's decimals; show them at the tick.
      out.push({ key, value: usdIn(d.value) });
    } else {
      const p = paise(d.paise);
      if (p === null) return null;
      out.push({ key, paise: p });
    }
  }
  return out;
}

export function decodeCard(body: unknown): CardView | null {
  const r = rec(body);
  if (r === null) return null;
  const side = sideFromApi(r.side);
  const symbol = text(r.symbol);
  const title = text(r.title);
  const leverage = whole(r.leverage);
  const marginMode = mode(r.margin_mode);
  const marginModes = decodeModes(r.margin_modes);
  const checks = decodeChecks(r.checks);
  const details = decodeDetails(r.details);
  const maxLoss = paise(r.max_loss_paise);
  const requested = paise(r.requested_max_loss_paise);
  const gain = paise(r.target_gain_paise);
  const funding = paise(r.funding_per_day_paise);
  const margin = paise(r.margin_paise);
  const entry = price(r.entry);
  const stop = price(r.stop);
  const entryPaise = paise(r.entry_paise);
  const stopPaise = paise(r.stop_paise);
  const liquidation = price(r.liquidation_price);
  const expires = whole(r.expires_in_seconds);
  const contracts = whole(r.contracts);
  const sameInBoth = text(r.same_in_both);
  const safetyLine = text(r.safety_line);
  const why = text(r.why);
  if (
    side === null ||
    symbol === null ||
    title === null ||
    leverage === null ||
    marginMode === null ||
    marginModes === null ||
    checks === null ||
    details === null ||
    maxLoss === null ||
    requested === null ||
    gain === null ||
    funding === null ||
    margin === null ||
    entry === null ||
    stop === null ||
    entryPaise === null ||
    stopPaise === null ||
    liquidation === null ||
    expires === null ||
    contracts === null ||
    sameInBoth === null ||
    safetyLine === null ||
    why === null
  ) {
    return null;
  }
  if (typeof r.allowed !== 'boolean' || typeof r.nearest_size !== 'boolean') return null;
  // A limit he set must read as a limit: an unknown order type is not a market one.
  if (r.order_type !== 'market' && r.order_type !== 'limit') return null;
  if (typeof r.rests !== 'boolean') return null;
  if (r.entry_note !== null && r.entry_note !== undefined && typeof r.entry_note !== 'string') {
    return null;
  }
  const target = r.target === null || r.target === undefined ? null : price(r.target);
  if (r.target !== null && r.target !== undefined && target === null) return null;
  const targetPaise =
    r.target_paise === null || r.target_paise === undefined ? null : paise(r.target_paise);
  if (r.target_paise !== null && r.target_paise !== undefined && targetPaise === null) return null;
  // A target in dollars must come with its rupees: the screen shows the rupees.
  if ((target === null) !== (targetPaise === null)) return null;
  const cardId = r.card_id === null ? null : text(r.card_id);
  if (r.card_id !== null && cardId === null) return null;
  return {
    cardId,
    symbol,
    side,
    title,
    contracts: String(contracts),
    leverage,
    marginMode,
    marginModes,
    orderType: r.order_type,
    rests: r.rests,
    entryNote: typeof r.entry_note === 'string' ? r.entry_note : null,
    sameInBoth,
    maxLossPaise: maxLoss,
    requestedMaxLossPaise: requested,
    nearestSize: r.nearest_size,
    targetGainPaise: gain,
    fundingPerDayPaise: funding,
    marginPaise: margin,
    entry,
    stop,
    target,
    entryPaise,
    stopPaise,
    targetPaise,
    liquidationPrice: liquidation,
    safetyLine,
    gapWarning: typeof r.gap_warning === 'string' ? r.gap_warning : null,
    why,
    checks,
    allowed: r.allowed,
    blockReason: typeof r.block_reason === 'string' ? r.block_reason : null,
    details,
    expiresInSeconds: expires,
  };
}

// ---------------------------------------------------------------------------
// The paper account, for the figures the ladder is drawn from
// ---------------------------------------------------------------------------

export interface PositionsView {
  /** Integer paise, summed. */
  marginHeldPaise: bigint;
  /** Realised plus unrealised, integer paise, summed; null if any is unknown. */
  resultPaise: bigint | null;
}

export function decodePositions(body: unknown): PositionsView | null {
  const list = rec(body)?.positions;
  if (!Array.isArray(list)) return null;
  let margin = 0n;
  let result: bigint | null = 0n;
  for (const item of list) {
    const p = rec(item);
    if (p === null) return null;
    const held = whole(p.margin_paise);
    const realised = whole(p.realised_paise);
    if (held === null || realised === null) return null;
    margin += BigInt(held);
    const open = whole(p.unrealised_paise);
    result = result === null || open === null ? null : result + BigInt(realised) + BigInt(open);
  }
  return { marginHeldPaise: margin, resultPaise: result };
}

/** `GET /v1/account`: the paper wallet's own figures, integer paise. */
export interface ShellAccount {
  /** Balance plus what the open positions are worth now. */
  equityPaise: bigint;
  /** Margin the open positions hold. */
  lockedPaise: bigint;
  /** Equity less locked margin: what a new trade can use, as the api states it. */
  freePaise: bigint;
  openPositions: number;
}

/**
 * The account as the engine's wallet states it - closed trades, fees and
 * funding included. Nothing is worked out here: every figure is the api's.
 */
export function decodeShellAccount(body: unknown): ShellAccount | null {
  const r = rec(body);
  if (r === null) return null;
  const equity = whole(r.equity_paise);
  const locked = whole(r.locked_margin_paise);
  const free = whole(r.free_paise);
  const open = whole(r.open_positions);
  if (equity === null || locked === null || free === null || open === null || open < 0) {
    return null;
  }
  return {
    equityPaise: BigInt(equity),
    lockedPaise: BigInt(locked),
    freePaise: BigInt(free),
    openPositions: open,
  };
}

/** `{ starting_paise, default_risk_paise }` from `GET /v1/paper-account`. */
export function decodePaperAccountLite(
  body: unknown,
): { startingPaise: bigint; defaultRiskPaise: string } | null {
  const r = rec(body);
  if (r === null) return null;
  const starting = whole(r.starting_paise);
  const risk = paise(r.default_risk_paise);
  if (starting === null || starting <= 0 || risk === null) return null;
  return { startingPaise: BigInt(starting), defaultRiskPaise: risk };
}

// ---------------------------------------------------------------------------
// Placing an order, and reading positions and orders back
// ---------------------------------------------------------------------------

/** `POST /v1/orders`. Every field is the server's; nothing is filled from the request. */
export interface PlacedView {
  cardId: string;
  marginMode: MarginMode;
  placed: boolean;
  /** The server's one sentence: why it was placed, or why it was not. */
  message: string;
  blockReason: string | null;
  entryOrderId: string | null;
  stopOrderId: string | null;
  protected: boolean;
  filledContracts: number;
  averageEntry: string | null;
  /**
   * Where the stop stands, as the api says: `in_place` (on the book), `after_fill`
   * (a resting entry: the stop goes on when it fills) or `not_confirmed`. Null
   * only when an older api does not send it; the screen then falls back to
   * `protected` and the fill count.
   */
  stopStatus: StopStatus | null;
}

export function decodePlaced(body: unknown): PlacedView | null {
  const r = rec(body);
  if (r === null) return null;
  const cardId = text(r.card_id);
  const marginMode = mode(r.margin_mode);
  const message = text(r.message);
  const filled = whole(r.filled_contracts);
  if (cardId === null || marginMode === null || message === null || filled === null) return null;
  if (typeof r.placed !== 'boolean' || typeof r.protected !== 'boolean') return null;
  if (filled < 0) return null;
  const average =
    r.average_entry === null || r.average_entry === undefined ? null : price(r.average_entry);
  if (r.average_entry !== null && r.average_entry !== undefined && average === null) return null;
  const entryId =
    r.entry_order_id === null || r.entry_order_id === undefined ? null : text(r.entry_order_id);
  const stopId =
    r.stop_order_id === null || r.stop_order_id === undefined ? null : text(r.stop_order_id);
  // A placement with no entry order id is not a placement, whatever `placed` says.
  if (r.placed && entryId === null) return null;
  return {
    cardId,
    marginMode,
    placed: r.placed,
    message,
    blockReason:
      typeof r.block_reason === 'string' && r.block_reason !== '' ? r.block_reason : null,
    entryOrderId: entryId,
    stopOrderId: stopId,
    protected: r.protected,
    filledContracts: filled,
    averageEntry: average,
    stopStatus: stopStatusOf(r.stop_status),
  };
}

export type StopStatus = 'in_place' | 'after_fill' | 'not_confirmed';

export function stopStatusOf(value: unknown): StopStatus | null {
  return value === 'in_place' || value === 'after_fill' || value === 'not_confirmed' ? value : null;
}

export interface PositionRow {
  symbol: string;
  displayName: string;
  side: Side;
  contracts: number;
  averageEntry: string;
  mark: string | null;
  markAgeSeconds: number | null;
  /** Integer paise, or null when there is no fresh price to measure against. */
  unrealisedPaise: string | null;
  realisedPaise: string;
  leverage: number | null;
  marginPaise: string | null;
  liquidationPrice: string | null;
  marginMode: MarginMode;
  stopPrice: string | null;
  targetPrice: string | null;
  protected: boolean;
  openedAt: string;
  /**
   * Rupees lost if the stop fills at its price, fees and funding in (integer
   * paise). **Positive is a loss; negative means the stop sits past the entry
   * and locks in a gain.** Null without a stop or FX. Not to be confused with
   * the move-stop response's field of the same name, which is signed the
   * other way (what the trade ends at).
   */
  lossAtStopPaise: string | null;
  /** How far the price can still move against him before the stop fills. Negative: already through. */
  distanceToStopPaise: string | null;
  /**
   * Rupees made if the target fills, integer paise, when the api sends it
   * (`gain_at_target_paise`). Absent until it does: the screen then shows the
   * target's price only, and never works a gain out itself.
   */
  gainAtTargetPaise?: string | null;
}

/** An optional integer-paise field: null or absent is null, anything else must be whole. */
function optionalPaise(value: unknown): string | null | undefined {
  if (value === null || value === undefined) return null;
  return paise(value) ?? undefined;
}

function optionalPrice(value: unknown): string | null | undefined {
  if (value === null || value === undefined) return null;
  return price(value) ?? undefined;
}

export function decodePositionList(body: unknown): PositionRow[] | null {
  const list = rec(body)?.positions;
  if (!Array.isArray(list)) return null;
  const rows: PositionRow[] = [];
  for (const item of list) {
    const p = rec(item);
    if (p === null) return null;
    const symbol = text(p.symbol);
    const displayName = text(p.display_name);
    const side = sideFromApi(p.side);
    const contracts = whole(p.contracts);
    const average = price(p.average_entry);
    const realised = paise(p.realised_paise);
    const marginMode = mode(p.margin_mode);
    const openedAt = text(p.opened_at);
    const mark = optionalPrice(p.mark);
    const liquidation = optionalPrice(p.liquidation_price);
    const stop = optionalPrice(p.stop_price);
    const target = optionalPrice(p.target_price);
    const unrealised = p.unrealised_paise === null ? null : paise(p.unrealised_paise);
    const margin = p.margin_paise === null ? null : paise(p.margin_paise);
    const leverage = p.leverage === null ? null : whole(p.leverage);
    const age = p.mark_age_seconds === null ? null : whole(p.mark_age_seconds);
    const lossAtStop = optionalPaise(p.loss_at_stop_paise);
    const distanceToStop = optionalPaise(p.distance_to_stop_paise);
    if (
      lossAtStop === undefined ||
      distanceToStop === undefined ||
      symbol === null ||
      displayName === null ||
      side === null ||
      contracts === null ||
      average === null ||
      realised === null ||
      marginMode === null ||
      openedAt === null ||
      mark === undefined ||
      liquidation === undefined ||
      stop === undefined ||
      target === undefined ||
      typeof p.protected !== 'boolean'
    ) {
      return null;
    }
    // A missing optional that was present-but-bad is a bad row, not "none".
    if (
      (p.unrealised_paise !== null && unrealised === null) ||
      (p.margin_paise !== null && margin === null) ||
      (p.leverage !== null && leverage === null) ||
      (p.mark_age_seconds !== null && age === null)
    ) {
      return null;
    }
    rows.push({
      symbol,
      displayName,
      side,
      contracts,
      averageEntry: average,
      mark,
      markAgeSeconds: age,
      unrealisedPaise: unrealised,
      realisedPaise: realised,
      leverage,
      marginPaise: margin,
      liquidationPrice: liquidation,
      marginMode,
      stopPrice: stop,
      targetPrice: target,
      protected: p.protected,
      openedAt,
      lossAtStopPaise: lossAtStop,
      distanceToStopPaise: distanceToStop,
      gainAtTargetPaise: optionalPaise(p.gain_at_target_paise) ?? null,
    });
  }
  return rows;
}

/** `GET /v1/positions`'s account-wide figure: the loss if every open stop filled. */
export interface PositionsRisk {
  /** Integer paise, zero or more; null when any open position's loss is unknown. */
  atRiskIfAllStopsHitPaise: string | null;
}

export function decodePositionsRisk(body: unknown): PositionsRisk | null {
  const r = rec(body);
  if (r === null) return null;
  const total = optionalPaise(r.at_risk_if_all_stops_hit_paise);
  if (total === undefined || (total !== null && total.startsWith('-'))) return null;
  return { atRiskIfAllStopsHitPaise: total };
}

export interface OrderRow {
  orderId: string;
  symbol: string;
  displayName: string;
  role: string;
  side: Side;
  orderType: string;
  sizeContracts: number;
  filledContracts: number;
  limitPrice: string | null;
  stopPrice: string | null;
  state: string;
  stateReason: string | null;
  createdAt: string;
}

export function decodeOrderList(body: unknown): OrderRow[] | null {
  const list = rec(body)?.orders;
  if (!Array.isArray(list)) return null;
  const rows: OrderRow[] = [];
  for (const item of list) {
    const o = rec(item);
    if (o === null) return null;
    const orderId = text(o.order_id);
    const symbol = text(o.symbol);
    const displayName = text(o.display_name);
    const role = text(o.role);
    const side = sideFromApi(o.side);
    const orderType = text(o.order_type);
    const size = whole(o.size_contracts);
    const filled = whole(o.filled_contracts);
    const state = text(o.state);
    const createdAt = text(o.created_at);
    const limit = optionalPrice(o.limit_price);
    const stop = optionalPrice(o.stop_price);
    if (
      orderId === null ||
      symbol === null ||
      displayName === null ||
      role === null ||
      side === null ||
      orderType === null ||
      size === null ||
      filled === null ||
      state === null ||
      createdAt === null ||
      limit === undefined ||
      stop === undefined
    ) {
      return null;
    }
    rows.push({
      orderId,
      symbol,
      displayName,
      role,
      side,
      orderType,
      sizeContracts: size,
      filledContracts: filled,
      limitPrice: limit,
      stopPrice: stop,
      state,
      stateReason: typeof o.state_reason === 'string' ? o.state_reason : null,
      createdAt,
    });
  }
  return rows;
}

// ---------------------------------------------------------------------------
// `GET /v1/account`: the paper wallet's own figures (S25's summary strip)
// ---------------------------------------------------------------------------

/** Every figure is integer paise as the wallet states it; nothing is summed here. */
export interface AccountView {
  unrealisedPaise: string;
  freePaise: string;
  lockedMarginPaise: string;
  openPositions: number;
}

export function decodeAccount(body: unknown): AccountView | null {
  const r = rec(body);
  if (r === null) return null;
  const unrealised = paise(r.unrealised_paise);
  const free = paise(r.free_paise);
  const locked = paise(r.locked_margin_paise);
  const open = whole(r.open_positions);
  if (unrealised === null || free === null || locked === null || open === null || open < 0) {
    return null;
  }
  return {
    unrealisedPaise: unrealised,
    freePaise: free,
    lockedMarginPaise: locked,
    openPositions: open,
  };
}
