/**
 * Home's answers (S11), decoded without trust. Each returns `null` for a
 * shape it cannot read, and the caller says "not available" rather than
 * drawing a number. Pure: no fetch, so the tests can hold them.
 */

import { LOOKAHEAD_DAYS, type CalendarAnswer, type CalendarEventWire } from '../../calendar';
import { INSTRUMENTS } from '../../instruments';
import { needsAction, type AlertRow } from '../../wire/trust';
import { API_SYMBOL } from '../symbols';

type Rec = Record<string, unknown>;

function rec(value: unknown): Rec | null {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Rec)
    : null;
}

function whole(value: unknown): number | null {
  return typeof value === 'number' && Number.isSafeInteger(value) ? value : null;
}

function str(value: unknown): string | null {
  return typeof value === 'string' && value !== '' ? value : null;
}

export interface HomeAccount {
  startingPaise: number;
  /** Balance plus what open positions are worth now: closed trades, fees and funding included. */
  equityPaise: number;
  lockedPaise: number;
  freePaise: number;
  unrealisedPaise: number;
  openPositions: number;
}

export function decodeAccount(value: unknown): HomeAccount | null {
  const r = rec(value);
  if (r === null) return null;
  const startingPaise = whole(r.starting_paise);
  const equityPaise = whole(r.equity_paise);
  const lockedPaise = whole(r.locked_margin_paise);
  const freePaise = whole(r.free_paise);
  const unrealisedPaise = whole(r.unrealised_paise);
  const openPositions = whole(r.open_positions);
  if (
    startingPaise === null ||
    equityPaise === null ||
    lockedPaise === null ||
    freePaise === null ||
    unrealisedPaise === null ||
    openPositions === null
  ) {
    return null;
  }
  return { startingPaise, equityPaise, lockedPaise, freePaise, unrealisedPaise, openPositions };
}

export interface HomeAlerts {
  /** The newest approval still waiting for him, if any. */
  needsYou: AlertRow | null;
  /** The trading day of the newest daily summary alert, `YYYY-MM-DD`. */
  summaryDay: string | null;
}

const SUMMARY_LINK = /^\/summary\/(\d{4}-\d{2}-\d{2})$/;

export function readHomeAlerts(rows: readonly AlertRow[]): HomeAlerts {
  const needsYou = rows.find(needsAction) ?? null;
  let summaryDay: string | null = null;
  for (const row of rows) {
    if (row.kind !== 'daily_summary') continue;
    const day = row.href ? SUMMARY_LINK.exec(row.href)?.[1] : undefined;
    if (day) {
      summaryDay = day;
      break;
    }
  }
  return { needsYou, summaryDay };
}

export interface SummaryTrade {
  orderId: string;
  instrument: string;
  direction: string;
  netPaise: number;
}

export interface SummaryOpen {
  instrument: string;
  side: string;
  protected: boolean;
}

export interface HomeSummary {
  tradingDay: string;
  closedCount: number;
  netPaise: number;
  trades: SummaryTrade[];
  open: SummaryOpen[];
  openCount: number;
  unprotectedCount: number;
  stopouts: number;
}

export function decodeSummary(value: unknown): HomeSummary | null {
  const r = rec(value);
  if (r === null) return null;
  const tradingDay = str(r.trading_day);
  const closedCount = whole(r.closed_count);
  const netPaise = whole(r.net_paise);
  const openCount = whole(r.open_count);
  const unprotectedCount = whole(r.unprotected_count);
  const stopouts = whole(r.stopouts) ?? 0;
  if (
    tradingDay === null ||
    closedCount === null ||
    netPaise === null ||
    openCount === null ||
    unprotectedCount === null ||
    !Array.isArray(r.trades) ||
    !Array.isArray(r.open)
  ) {
    return null;
  }
  const trades: SummaryTrade[] = [];
  for (const item of r.trades) {
    const t = rec(item);
    const orderId = str(t?.order_id);
    const instrument = str(t?.instrument);
    const direction = str(t?.direction);
    const net = whole(t?.net_paise);
    if (orderId === null || instrument === null || direction === null || net === null) return null;
    trades.push({ orderId, instrument, direction, netPaise: net });
  }
  const open: SummaryOpen[] = [];
  for (const item of r.open) {
    const p = rec(item);
    const instrument = str(p?.instrument);
    const side = str(p?.side);
    if (instrument === null || side === null || typeof p?.protected !== 'boolean') return null;
    open.push({ instrument, side, protected: p.protected });
  }
  return {
    tradingDay,
    closedCount,
    netPaise,
    trades,
    open,
    openCount,
    unprotectedCount,
    stopouts,
  };
}

export interface AgentState {
  /** The mandate's status ("active", "paused", ...) or null when none is signed. */
  status: string | null;
  instruments: string[];
}

export function decodeAgentState(value: unknown): AgentState | null {
  const r = rec(value);
  if (r === null) return null;
  if (r.current === null || r.current === undefined) return { status: null, instruments: [] };
  const current = rec(r.current);
  if (current === null) return null;
  const instruments = Array.isArray(current.instruments)
    ? current.instruments.filter((i): i is string => typeof i === 'string')
    : [];
  return { status: str(current.status), instruments };
}

// ---------------------------------------------------------------------------
// "If every stop hit", and how far each trade is from its stop
// ---------------------------------------------------------------------------

export interface StopFigures {
  /** Rupees lost if this stop fills, fees and funding in; negative locks in a gain. */
  lossAtStopPaise: number | null;
  /** How far the price can still move against it before the stop; negative once through. */
  distanceToStopPaise: number | null;
}

export interface StopRisk {
  /**
   * The engine's own total (`at_risk_if_all_stops_hit_paise`). Null when the
   * server could not count one; the card then draws no figure, and never adds
   * the rows up itself.
   */
  atRiskPaise: number | null;
  /** Keyed by the api symbol. */
  bySymbol: Record<string, StopFigures>;
}

function wholeOrNull(value: unknown): number | null | undefined {
  if (value === null || value === undefined) return null;
  return whole(value) ?? undefined;
}

export function decodeStopRisk(value: unknown): StopRisk | null {
  const r = rec(value);
  if (r === null || !Array.isArray(r.positions)) return null;
  const atRisk = wholeOrNull(r.at_risk_if_all_stops_hit_paise);
  if (atRisk === undefined) return null;
  const bySymbol: Record<string, StopFigures> = {};
  for (const item of r.positions) {
    const p = rec(item);
    const symbol = str(p?.symbol);
    const loss = wholeOrNull(p?.loss_at_stop_paise);
    const distance = wholeOrNull(p?.distance_to_stop_paise);
    if (symbol === null || loss === undefined || distance === undefined) return null;
    bySymbol[symbol] = { lossAtStopPaise: loss, distanceToStopPaise: distance };
  }
  return { atRiskPaise: atRisk, bySymbol };
}

/**
 * Assumption: "close to its stop" is within a quarter of what the stop would
 * lose. Only a flag for the row's wording; no figure is derived from it.
 */
export const NEAR_STOP_SHARE = 4;

export function nearStop(distancePaise: number | null, lossPaise: number | null): boolean {
  if (distancePaise === null || lossPaise === null || lossPaise <= 0) return false;
  return distancePaise * NEAR_STOP_SHARE <= lossPaise;
}

// ---------------------------------------------------------------------------
// The calendar, across every market
// ---------------------------------------------------------------------------

/** The events still ahead inside the lookahead, soonest first. */
export function upcomingEvents(answer: CalendarAnswer, now: Date): CalendarEventWire[] {
  const from = now.getTime();
  const horizon = from + LOOKAHEAD_DAYS * 86_400_000;
  return answer.events
    .filter((e) => e.startsAt.getTime() > from && e.startsAt.getTime() <= horizon)
    .sort((a, b) => a.startsAt.getTime() - b.startsAt.getTime());
}

const IST_MS = 330 * 60_000;
const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];

/** "Today 9:00 pm", "Tomorrow 7:00 pm", "Fri 9:15 am", on India's clock. */
export function istWhen(at: Date, now: Date): string {
  const there = new Date(at.getTime() + IST_MS);
  const here = new Date(now.getTime() + IST_MS);
  const dayOf = (d: Date) => Math.floor(d.getTime() / 86_400_000);
  const gap = dayOf(there) - dayOf(here);
  const day = gap === 0 ? 'Today' : gap === 1 ? 'Tomorrow' : WEEKDAYS[there.getUTCDay()];
  const h = there.getUTCHours();
  const m = String(there.getUTCMinutes()).padStart(2, '0');
  return `${day} ${h % 12 === 0 ? 12 : h % 12}:${m} ${h < 12 ? 'am' : 'pm'}`;
}

const SHORT_NAME: Record<string, string> = Object.fromEntries(
  INSTRUMENTS.map((i) => [
    API_SYMBOL[i.id] ?? i.id,
    i.plainName.replace(/\s*\(tracks [^)]*\)$/, ''),
  ]),
);

/**
 * The first name he gave when he asked for access: `GET /v1/me`'s `first_name`
 * (older shapes: `display_name` or `name`). Null without one, and home then
 * greets without a name; nothing is guessed from the email address.
 */
export function decodeFirstName(value: unknown): string | null {
  const r = rec(value);
  const raw = r?.first_name ?? r?.display_name ?? r?.name;
  if (typeof raw !== 'string') return null;
  const first = raw.trim().split(/\s+/)[0] ?? '';
  return first.length >= 1 && first.length <= 30 ? first : null;
}

/** "Gold", "Nasdaq 100": the app's names for api symbols; unknown ones are left out. */
export function marketNames(symbols: readonly string[]): string[] {
  return symbols.flatMap((s) => (SHORT_NAME[s] ? [SHORT_NAME[s]] : []));
}
