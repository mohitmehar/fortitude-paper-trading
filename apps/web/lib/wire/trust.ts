/**
 * The shapes S27–S32 read, as the api actually answers them.
 *
 * Every one of these screens is reachable from a push notification, so none of
 * them may approve, sign or widen anything (rule 15). That shows up in the
 * types: a limit carries `tightenable`, never `widenable`, and there is no
 * field anywhere here that a signature would set.
 * `apps/web/tests/screen-guards.test.ts` fails the build if an approval control
 * appears on one.
 *
 * These were written against the shapes Module 4 asked for, and
 * `docs/schema-requests/module-4.md` section 10 then checked them against the
 * api. **Where the two differed the api won**, and the differences are named
 * here rather than smoothed over, because a type that flatters the server is
 * how a screen comes to render `undefined`:
 *
 * - **The alerts centre has no `filter` query.** All / Needs you / Missed are a
 *   view over the rows the screen already holds, so `AlertsResponse` carries
 *   every row and `needsAction` and `missed` are read off `kind` and `held`.
 * - **Settings is four calls, not one.** `/v1/me/settings`,
 *   `/v1/me/access-log`, `/v1/paper-account` and `/v1/export`, each with its
 *   own type below, composed by the page.
 * - **A trace section is a title and sentences.** `why.py` builds seven
 *   sections of finished lines; it does not send keyed sections, numbered
 *   checks or the nudge as their own fields, so the screen no longer pretends
 *   to have them.
 * - **Quiet hours are `start` and `end` on the wire** and `from` and `to` here.
 *   The rename happens once, in `lib/api/decode/trust.ts`.
 */

import type { NudgePattern, Paise } from '../contracts';

// ---------------------------------------------------------------------------
// S27: the limits he signed, the guards, and the autonomy ladder
// ---------------------------------------------------------------------------

export interface SignedLimit {
  /** per_trade, day, account_day, total, leverage, open, trades. Absent from an older api. */
  id?: string;
  label: string;
  /** A rupee limit, as integer paise. */
  paise?: Paise;
  /** A limit that is not money: "5x", "3 at a time". */
  value?: string;
  /** What happens when it is reached. */
  note: string;
  /** True when he may lower it here (`PUT /v1/limits`). Nothing raises one. */
  tightenable: boolean;
  /**
   * The lowest the server lets it go: integer paise for a rupee limit, a count
   * otherwise. Absent where the limit cannot be tightened from this screen.
   */
  tightenMin?: string;
}

/**
 * A revenge guard (K2). These are defaults he can tighten and **never
 * loosen** (principle 15), so the type has no field that would.
 */
export interface GuardState {
  id: string;
  name: string;
  description: string;
  /** `armed` is the resting state; `active` means it is holding him back now. */
  state: 'armed' | 'active';
  /** "No new trades until 5:30 in the morning." */
  activeNote?: string;
}

/** When a pause lifts. Null where the api has no end for it: the kill switch. */
export interface PausedUntil {
  reason: string;
  until: string | null;
}

export interface RunAutonomy {
  id: string;
  name: string;
  kind: 'strategy' | 'rules' | 'agent';
  instrument: string;
  /** What he chose at switch-on (D14). The agent is always `confirm_each` (D8). */
  approval: 'confirm_each' | 'automatic';
  /** Why the approval mode cannot change, when it cannot (Q18 for the agent). */
  approvalNote?: string;
  confirmedTrades: number;
  confirmedTradesNeeded: number;
  cleanDays: number;
  cleanDaysNeeded: number;
  /**
   * True for a strategy or a rule, whose mode is his choice at switch-on (D14).
   *
   * `limits.py` leaves the field off an agent run altogether rather than
   * sending false, because the agent always asks (Q18) - so absent reads as
   * false here and `approvalNote` is what the screen shows instead.
   */
  automaticAvailable: boolean;
  /** Set when this run is paused: the reason and when it lifts. */
  paused?: PausedUntil;
  /** Approval cards that expired, counted per run (N2). */
  missedCards: number;
  /** "Asks you each time" / "Places trades for you". Absent on the agent and on an older api. */
  modeLabel?: string;
  /** When it last looked at the market and when it looks next, in the server's words. */
  checkLine?: string;
  /** When its mandate ends (ISO), or null when it has no end. */
  endsAt?: string | null;
  /** What it last decided and what came of it, in the server's words. */
  lastSignal?: { at: string; line: string };
  /**
   * Switched off or past its end date, with its trade still open. It makes no
   * new trades, so it is listed but never counted as running.
   */
  ended?: boolean;
  /** A trade it is asking him about, open until `until` (ISO). */
  waiting?: { signalId: string; until: string };
}

export interface LimitsResponse {
  /** Set when everything is paused: the account limit, a guard, or the kill switch. */
  pausedBanner?: PausedUntil;
  accountLimits: SignedLimit[];
  guards: GuardState[];
  runs: RunAutonomy[];
  /** "You can lower any of these here. Raising one needs your signature…" */
  tightenOnlyNote: string;
  /** What today has used, counted as the risk engine counts it. Absent from an older api. */
  today?: LimitsToday;
  /** When he last tightened one (ISO), or null while the standard limits apply. */
  tightenedAt: string | null;
}

/** One K1 meter, worked out on the server (lib/server/limits-meters.ts). */
export interface Meter {
  /** 0-100, rounded down: how much of the limit today has used. */
  pct: number;
  /** What is left before the limit: integer paise, or a count. Never below zero. */
  left: string;
}

export interface LimitMeters {
  day?: Meter;
  accountDay?: Meter;
  total?: Meter;
  open?: Meter;
  trades?: Meter;
  /**
   * "If every stop hit": the engine's own total from `/v1/positions`, against
   * what today's limit still allows. `paise` is that total; the meter's `left`
   * is the daily room that would remain. Absent without open positions' figures.
   */
  openRisk?: Meter & { paise: string; roomPaise: string };
  /** The biggest single open trade's loss at its stop, against the per-trade limit. */
  biggestTrade?: Meter & { paise: string };
}

/**
 * K1's meters: what today has used of each limit, from the same reads the
 * engine's risk context makes. Losses are losses (a gain counts as none).
 */
export interface LimitsToday {
  /** His own trades' realised loss today. */
  lossPaise: Paise;
  /** Every owner's realised loss today: him, his strategies and his agent. */
  accountLossPaise: Paise;
  /** Realised loss across every closed trade, ever. */
  totalLossPaise: Paise;
  openPositions: number;
  entriesToday: number;
  /** When the trading day turns over (00:00 UTC), ISO-8601. */
  resetsAt: string;
}

// ---------------------------------------------------------------------------
// S28: "Why did this happen"
// ---------------------------------------------------------------------------

/**
 * One of the seven sections, in `why.SECTIONS` order: Cause, Card, Approval,
 * Risk checks, Orders and states, Fills and costs, Result.
 *
 * `lines` are finished sentences. The eight risk checks are lines in the
 * "Risk checks" section, one per check, with the check's number already in the
 * sentence; the nudge he was shown is a line under "Orders and states". The
 * screen renders them in the order they arrive and has nothing that reorders
 * or hides one.
 */
export interface TraceSection {
  title: string;
  lines: string[];
}

/**
 * Spec 06's order, which the screen must not reorder: `why.SECTIONS`, verbatim.
 *
 * The api sends the sections in this order and the page renders them as they
 * arrive, so this list is here to be *asserted* against, not to sort by.
 */
export const TRACE_SECTION_TITLES = [
  'Cause',
  'Card',
  'Approval',
  'Risk checks',
  'Orders and states',
  'Fills and costs',
  'Result',
] as const;

export interface WhyResponse {
  /** The Fortitude order id: FT-1124-0047. */
  orderId: string;
  /**
   * False when no card and no transition explains the order. The page still
   * loads; the Cause section says so in its own words.
   */
  causeRecorded: boolean;
  /** `manual`, `chart`, `rules`, `strategy`, `agent`, `link_image`, `news`, `none`. */
  mode: string;
  /** Null while nothing has filled: there is no result to show yet. */
  resultPaise: Paise | null;
  sections: TraceSection[];
  /** Every stop move on the trade, made or refused, oldest first. Empty from an older api. */
  stopMoves: StopMove[];
}

/** One stop move from `stop_moves[]` on the why response. */
export interface StopMove {
  /** ISO-8601. */
  at: string;
  /** Dollar prices a unit, as the record stores them. */
  fromPrice: string | null;
  toPrice: string | null;
  /** Rupees at risk before and after the move (integer paise), when recorded. */
  previousAtRiskPaise: Paise | null;
  atRiskPaise: Paise | null;
  verdict: 'passed' | 'refused';
}

// ---------------------------------------------------------------------------
// S29-S30: the alerts centre and quiet hours
// ---------------------------------------------------------------------------

export type AlertKind =
  | 'card_needs_approval'
  | 'strategy_signal'
  | 'strategy_exit'
  | 'order_filled'
  | 'stop_or_target_hit'
  | 'stop_filled_worse'
  | 'forced_close'
  | 'limit_or_guard_hit'
  | 'price_feed_down'
  | 'margin_low'
  | 'funding_high'
  | 'us_close_open_positions'
  | 'daily_summary'
  | 'mandate_expiring';

export interface AlertRow {
  id: string;
  /** `alerts.kind`. Not a closed set on the wire: a new kind is a row, not a crash. */
  kind: string;
  severity: 'normal' | 'critical';
  title: string;
  /** One line. No direction, no price target, no secret (N1). */
  body: string;
  /** IST, as the server formatted it. */
  at: string;
  read: boolean;
  /** `alerts.held`: it arrived in his quiet hours and was not pushed. */
  held: boolean;
  /** The exact card or screen to open. Absent where a tap should approve nothing. */
  href?: string;
}

/** `GET /v1/alerts/{id}`: the alert, now read, and where it opens. */
export interface AlertOpened extends AlertRow {
  /** The page it opens, or undefined when it opens nothing (rule 15). */
  open?: string;
}

/**
 * `GET /v1/summary/{day}` (C3): one trading day, as the 20:00 job stored it.
 * Every rupee figure is integer paise, worked out by the api from his records.
 */
export interface DaySummaryTrade {
  orderId: string;
  instrument: string;
  direction: string;
  netPaise: Paise;
}

export interface DaySummaryOpen {
  instrument: string;
  side: string;
  protected: boolean;
  unrealisedPaise: Paise | null;
}

export interface DaySummary {
  tradingDay: string;
  closedCount: number;
  netPaise: Paise;
  trades: DaySummaryTrade[];
  open: DaySummaryOpen[];
  openCount: number;
  unprotectedCount: number;
}

export interface QuietHours {
  /** "23:00", IST, in 30-minute steps. May cross midnight. */
  from: string;
  to: string;
}

/** The default window (N2), for a trader with no preferences row yet. */
export const DEFAULT_QUIET_HOURS: QuietHours = { from: '23:00', to: '07:00' };

/**
 * `GET /v1/alerts?limit`. There is no filter on the wire by design: the three
 * tabs are a view over these rows (section 10).
 */
export interface AlertsResponse {
  rows: AlertRow[];
  unread: number;
  /** "2 arrived while you were asleep." Set only when some were held. */
  heldNote?: string;
  /** The admin's kill switch. */
  paused: boolean;
}

/** The three tabs. A view the screen owns, not a query it sends. */
export type AlertFilter = 'all' | 'needs_action' | 'missed' | 'trades' | 'limits' | 'system';

/**
 * Which rows each tab shows, decided here so the page and the spec agree.
 *
 * **Needs you**: an approval card that is still unread. **Missed**: an approval
 * that arrived inside quiet hours, so it did not sound - `held` is the api's
 * own column and the reason N2 exists. A run's question (`strategy_signal`) raised in
 * quiet hours is not missed: it stays open until the morning (ADR 0015).
 */
const ASKS_HIM = new Set(['card_needs_approval', 'strategy_signal']);

export function needsAction(row: AlertRow): boolean {
  return ASKS_HIM.has(row.kind) && !row.read;
}

export function missed(row: AlertRow): boolean {
  return row.kind === 'card_needs_approval' && row.held;
}

/**
 * The design's other three chips (alerts.html): what a row is about. Read off
 * `kind` alone; a kind this build does not know is a trade row, the safe
 * default for something he may need to look at. Cards that need him are their
 * own tab and in none of these.
 */
export type AlertGroup = 'needs' | 'trades' | 'limits' | 'system';

const LIMIT_KINDS = new Set(['limit_or_guard_hit', 'mandate_expiring']);
const SYSTEM_KINDS = new Set([
  'price_feed_down',
  'margin_low',
  'funding_high',
  'us_close_open_positions',
  'daily_summary',
]);

export function alertGroup(row: AlertRow): AlertGroup {
  if (ASKS_HIM.has(row.kind)) return 'needs';
  if (LIMIT_KINDS.has(row.kind)) return 'limits';
  if (SYSTEM_KINDS.has(row.kind)) return 'system';
  return 'trades';
}

export function matchesFilter(row: AlertRow, filter: AlertFilter): boolean {
  if (filter === 'needs_action') return needsAction(row);
  if (filter === 'missed') return missed(row);
  if (filter === 'trades' || filter === 'limits' || filter === 'system') {
    return alertGroup(row) === filter;
  }
  return true;
}

// ---------------------------------------------------------------------------
// S32: settings, which is four calls
// ---------------------------------------------------------------------------

/** `GET /v1/me/settings` -> `paper_account`. Null before the account exists. */
export interface PaperAccountSettings {
  startingPaise: Paise;
  /** The server's own rendering of the starting figure. */
  startingLabel: string;
  defaultRiskPaise: Paise;
  resetCount: number;
  /** The bounds a reset must stay inside, as paise (Rs 10,000 to Rs 10,00,000). */
  allowed: { minPaise: Paise; maxPaise: Paise; stepPaise: Paise };
}

export interface SessionRow {
  id: string;
  device: string;
  /** IST. */
  signedInAt: string;
  current: boolean;
}

export interface DeviceRow {
  id: string;
  device: string;
}

/** `GET /v1/me/settings`. */
export interface MeSettingsResponse {
  paperAccount: PaperAccountSettings | null;
  /** His answer to "How do you decide?", which sets his home screen (G5). */
  decide: string | null;
  quietHours: QuietHours | null;
  sessions: SessionRow[];
  devices: DeviceRow[];
  termsVersion: string;
}

/** `GET /v1/me/access-log`. */
export interface AccessLogRow {
  at: string;
  /** "You", or "Fortitude admin". */
  who: string;
  what: string;
  why: string;
}

/** `GET /v1/paper-account`. */
export interface PaperAccountResponse {
  startingPaise: Paise;
  defaultRiskPaise: Paise;
  resetCount: number;
}

/**
 * `GET /v1/export`.
 *
 * The tax note is the api's own wording verbatim (`copy.EXPORT_TAX_NOTE`),
 * which `fortitude_api.copy` has a scan over, so the screen must not
 * paraphrase it.
 */
export interface ExportResponse {
  taxNote: string;
  /** "2 positions are still open" - they are not in the trades file. */
  openNote?: string;
}

/**
 * The habit profile (T12).
 *
 * **No read endpoint exists.** `POST /v1/habit-profile/clear` answers with the
 * counts it cleared, and nothing answers with the counts as they stand, so
 * this block is the one part of S32 still served from a fixture. Filed in
 * `docs/schema-requests/module-4.md` section 11.
 */
export interface HabitProfile {
  patterns: { pattern: NudgePattern; label: string; count: number }[];
  /**
   * What clearing does, said accurately: the counting stops. Nothing in the
   * schema is deleted - a reset stamps `trade_pattern_tags.cleared_at` - so
   * this copy must not promise erasure.
   */
  clearNote: string;
  /** What he gets after clearing. */
  clearedNote: string;
}

/** `GET /v1/trading-status`: the admin's kill switch, on every signed-in screen. */
export interface TradingStatusResponse {
  paused: boolean;
  /** The api's own banner wording (`copy.TRADING_PAUSED_BANNER`). */
  banner: string | null;
  message: string | null;
}
