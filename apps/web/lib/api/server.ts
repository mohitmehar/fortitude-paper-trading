/**
 * What a server component calls. One function per screen, not per route.
 *
 * A screen asks for what it shows; whether that is one call or four is the
 * api's business, not the page's. `docs/schema-requests/module-4.md` section 10
 * named two places where the screen had assumed one call and the api has
 * several, and both are settled here rather than in a page:
 *
 * - **Settings is four calls**: `/v1/me/settings`, `/v1/me/access-log`,
 *   `/v1/paper-account` and `/v1/export`.
 * - **Admin approvals is two**: the pending requests and the approved traders.
 *
 * Each returns a decoded, camelCase value, or throws `ApiError` /
 * `ApiUnreachable` for the page to turn into an honest state. Nothing here
 * falls back to invented data: a screen that cannot read says so.
 */

import {
  decodeAccessLog,
  decodeAlertOpened,
  decodeAlerts,
  decodeExport,
  decodeLimits,
  decodeMeSettings,
  decodePaperAccount,
  decodeSummary,
  decodeTradingStatus,
  decodeWhy,
} from './decode/trust';
import {
  decodeAccessRequests,
  decodeAdminHealth,
  decodeAdminUsers,
  decodeAiCost,
  decodeKillSwitch,
} from './decode/admin';
import {
  decodeMarketplace,
  decodeStrategyCard,
  decodeSwitchOnDefaults,
} from './decode/marketplace';
import { decodeActivity, decodeEventCard, decodeMandate } from './decode/agent';
import { decodeCalendar, type CalendarAnswer } from '../calendar';
import { decodeMyRules, decodeRuleBacktest, decodeSupportedSummary } from './decode/rules';
import {
  decodeNews,
  decodeResearch,
  type NewsResponse,
  type ResearchResponse,
} from './decode/news';
import type { ActivityResponse, EventCardResponse, MandateDefaults } from '../wire/agent';
import { availableMarginPaise } from '@fortitude/ui';

import {
  decodeAccount,
  decodeOrderList,
  decodePaperAccountLite,
  decodePositionList,
  decodePositions,
  decodePositionsRisk,
  decodeShellAccount,
  type ShellAccount,
  type PositionsRisk,
  type AccountView,
  type OrderRow,
  type PositionRow,
} from './decode/trade';
import { ApiError, apiGet } from './transport';
import { calendarNoteFrom } from '../calendar';
import { decodeBakeoff, type BakeoffReadout } from './decode/bakeoff';
import { decodeClosedTrades, type ClosedTrades } from './decode/closed';
import type {
  AccessRequestsResponse,
  AdminHealthResponse,
  AdminUser,
  AiCostResponse,
  KillSwitch,
} from '../wire/admin';
import type {
  MarketplaceResponse,
  StrategyCardResponse,
  SwitchOnDefaults,
} from '../wire/marketplace';
import type { MyRule, RuleBacktestResponse } from '../wire/rules';
import type {
  AccessLogRow,
  AlertOpened,
  AlertsResponse,
  DaySummary,
  ExportResponse,
  LimitsResponse,
  MeSettingsResponse,
  PaperAccountResponse,
  TradingStatusResponse,
  WhyResponse,
} from '../wire/trust';

// ---------------------------------------------------------------------------
// S27, S28, S29-S30
// ---------------------------------------------------------------------------

export async function getLimits(): Promise<LimitsResponse> {
  return decodeLimits(await apiGet('/v1/limits'));
}

export async function getWhy(orderRef: string): Promise<WhyResponse> {
  return decodeWhy(await apiGet('/v1/orders/{order_ref}/why', { path: { order_ref: orderRef } }));
}

/**
 * Every alert, once.
 *
 * There is no `filter` on the wire (section 10): All / Needs you / Missed are
 * a view over these rows, so the page asks for a page size that covers them
 * and `matchesFilter` in `lib/wire/trust.ts` decides which tab shows which.
 */
export async function getAlerts(limit = 50): Promise<AlertsResponse> {
  return decodeAlerts(await apiGet('/v1/alerts', { query: { limit } }));
}

/**
 * One alert, opened (S30). **This is a write as well as a read:** the api marks
 * it read and audits that, so only a tap should call it - never a prefetch.
 */
export async function getAlert(alertId: string): Promise<AlertOpened> {
  return decodeAlertOpened(await apiGet('/v1/alerts/{alert_id}', { path: { alert_id: alertId } }));
}

/** The stored summary for one trading day (C3), `YYYY-MM-DD`. A day with none is a 404. */
export async function getSummary(day: string): Promise<DaySummary> {
  return decodeSummary(await apiGet('/v1/summary/{day}', { path: { day } }));
}

export async function getTradingStatus(): Promise<TradingStatusResponse> {
  return decodeTradingStatus(await apiGet('/v1/trading-status'));
}

// ---------------------------------------------------------------------------
// S32: four calls, one screen
// ---------------------------------------------------------------------------

export interface SettingsScreen {
  me: MeSettingsResponse;
  accessLog: AccessLogRow[];
  paperAccount: PaperAccountResponse;
  export: ExportResponse;
}

export async function getSettingsScreen(): Promise<SettingsScreen> {
  const [me, accessLog, paperAccount, exported] = await Promise.all([
    apiGet('/v1/me/settings'),
    apiGet('/v1/me/access-log'),
    apiGet('/v1/paper-account'),
    apiGet('/v1/export'),
  ]);
  return {
    me: decodeMeSettings(me),
    accessLog: decodeAccessLog(accessLog),
    paperAccount: decodePaperAccount(paperAccount),
    export: decodeExport(exported),
  };
}

// ---------------------------------------------------------------------------
// S20-S21
// ---------------------------------------------------------------------------

/**
 * The rules he has already written, newest first (S20).
 *
 * Each row carries the newest version's gate, so the list and S21 agree about
 * whether a rule may run: `rules.list_rules` and `rules.get_rule` read the same
 * stored backtest through the same function.
 */
export async function getRules(): Promise<MyRule[]> {
  return decodeMyRules(await apiGet('/v1/rules'));
}

/**
 * The same list with the parser's own "what I can read" sentence, for S20's
 * vocabulary card. Null from an api build that does not send it.
 */
export async function getRulesPage(): Promise<{
  rules: MyRule[];
  supportedSummary: string | null;
}> {
  const body = await apiGet('/v1/rules');
  return { rules: decodeMyRules(body), supportedSummary: decodeSupportedSummary(body) };
}

/**
 * One rule's results, the gate, the versions and the diff.
 *
 * S20's read-back is not here: it is a POST from the composer, and it answers
 * 503 in this build. See `fetchReadback` in `lib/api/browser.ts`.
 */
export async function getRule(ruleId: string): Promise<RuleBacktestResponse> {
  return decodeRuleBacktest(await apiGet('/v1/rules/{rule_id}', { path: { rule_id: ruleId } }));
}

/**
 * The switch-on step for one of his own rules (spec 08, P3: it opens S19).
 *
 * The same shape a marketplace strategy sends, with the rule's id in place of a
 * slug, so `SwitchOnForm` renders both. The form is given its own preview path,
 * because a rule re-prices at `/v1/rules/{id}/switch-on` and a strategy at
 * `/v1/strategies/{slug}/switch-on`.
 */
export async function getRuleSwitchOn(ruleId: string): Promise<SwitchOnDefaults> {
  return decodeSwitchOnDefaults(
    await apiGet('/v1/rules/{rule_id}/switch-on', { path: { rule_id: ruleId } }),
  );
}

// ---------------------------------------------------------------------------
// S17-S19
// ---------------------------------------------------------------------------

/**
 * The marketplace, **in the server's order** (M1).
 *
 * `list_strategies` sorts by robustness, then the smaller deepest fall, then
 * name. The page renders what arrives: `return` is never a sort key, and a
 * browser that re-sorted by it would turn the screen into a league table.
 */
export async function getMarketplace(): Promise<MarketplaceResponse> {
  return decodeMarketplace(await apiGet('/v1/strategies'));
}

export async function getStrategyCard(slug: string): Promise<StrategyCardResponse> {
  return decodeStrategyCard(await apiGet('/v1/strategies/{slug}', { path: { slug } }));
}

/**
 * The switch-on defaults (S19).
 *
 * Every figure is the server's, including each K1 ceiling and the K4 ladder:
 * the form shows them and the api refuses a limit above its ceiling itself.
 */
export async function getSwitchOnDefaults(slug: string): Promise<SwitchOnDefaults> {
  return decodeSwitchOnDefaults(
    await apiGet('/v1/strategies/{slug}/switch-on', { path: { slug } }),
  );
}

// ---------------------------------------------------------------------------
// S33: five calls, one screen
// ---------------------------------------------------------------------------

export interface AdminScreen {
  health: AdminHealthResponse;
  access: AccessRequestsResponse;
  users: AdminUser[];
  kill: KillSwitch;
  cost: AiCostResponse;
}

/**
 * The admin panel.
 *
 * Section 10: the screen showed pending requests and approved traders on one
 * tab, and they are **two calls** - `/v1/admin/access-requests` and
 * `/v1/admin/users`. With the kill switch and the AI cost that makes five, made
 * in parallel. Every one of them is admin-only, refused on the server, and
 * writes an `access_log` row per view.
 */
export async function getAdminScreen(): Promise<AdminScreen> {
  const [health, access, users, kill, cost] = await Promise.all([
    apiGet('/v1/admin/health'),
    // Only who is still waiting: the api's list is capped, so answered rows would push them out.
    apiGet('/v1/admin/access-requests', { query: { status: 'pending' } }),
    apiGet('/v1/admin/users'),
    apiGet('/v1/admin/kill'),
    apiGet('/v1/admin/ai-cost'),
  ]);
  return {
    health: decodeAdminHealth(health),
    access: decodeAccessRequests(access),
    users: decodeAdminUsers(users),
    kill: decodeKillSwitch(kill),
    cost: decodeAiCost(cost),
  };
}

// ---------------------------------------------------------------------------
// The trade card: the account figures the ladder is drawn from
// ---------------------------------------------------------------------------

export interface AccountFigures {
  /** Integer paise. Starting balance plus open results; see `getAccountFigures`. */
  equityPaise: bigint;
  /** Margin his open trades already hold, integer paise. */
  inUsePaise: bigint;
  /** What a new trade can draw on: `availableMarginPaise`, the one rule for it. */
  freePaise: bigint;
}

/**
 * Equity and margin in use, from the paper account and the open positions.
 *
 * **An approximation, and the one place it is made.** The api serves no
 * account-balance route yet, so equity is the starting balance plus the summed
 * realised and unrealised results of the open positions. It is exact for an
 * account with no history of closed trades (a new or reset one) and ignores
 * closed-trade results otherwise. The card, the sizing and every risk check
 * still use the engine's own wallet; this only feeds the ladder's cover figure.
 * A read-only account route in the api would remove the approximation.
 */
export async function getAccountFigures(): Promise<AccountFigures> {
  const [account, positions] = await Promise.all([
    apiGet('/v1/paper-account'),
    apiGet('/v1/positions'),
  ]);
  const acct = decodePaperAccountLite(account);
  const held = decodePositions(positions);
  if (acct === null || held === null || held.resultPaise === null) {
    throw new ApiError(
      502,
      '/v1/paper-account',
      'The service sent something this app could not read.',
    );
  }
  const equity = acct.startingPaise + held.resultPaise;
  return {
    equityPaise: equity,
    inUsePaise: held.marginHeldPaise,
    freePaise: availableMarginPaise(equity, held.marginHeldPaise),
  };
}

/**
 * The paper wallet as the api states it (`GET /v1/account`): equity, locked
 * margin and free money, with closed trades, fees and funding included. The
 * header's "Free X of Y" reads this, so it says exactly what the api says.
 */
export async function getShellAccount(): Promise<ShellAccount> {
  const view = decodeShellAccount(await apiGet('/v1/account'));
  if (view === null) throw new ApiError(502, '/v1/account', UNREADABLE_BODY);
  return view;
}

// ---------------------------------------------------------------------------
// S25: what is open, read from the server
// ---------------------------------------------------------------------------

const UNREADABLE_BODY = 'The service sent something this app could not read.';

export async function getPositions(): Promise<PositionRow[]> {
  const rows = decodePositionList(await apiGet('/v1/positions'));
  if (rows === null) throw new ApiError(502, '/v1/positions', UNREADABLE_BODY);
  return rows;
}

/** S25: the open positions and the server's "if every stop hit" total, from one read. */
export async function getPositionsWithRisk(): Promise<{
  positions: PositionRow[];
  risk: PositionsRisk;
}> {
  const body = await apiGet('/v1/positions');
  const positions = decodePositionList(body);
  const risk = decodePositionsRisk(body);
  if (positions === null || risk === null) {
    throw new ApiError(502, '/v1/positions', UNREADABLE_BODY);
  }
  return { positions, risk };
}

export async function getOrders(limit = 20): Promise<OrderRow[]> {
  const rows = decodeOrderList(await apiGet('/v1/orders', { query: { limit } }));
  if (rows === null) throw new ApiError(502, '/v1/orders', UNREADABLE_BODY);
  return rows;
}

/** His closed trades with each one's net result, and today's realised result (any device). */
export async function getClosedTrades(limit = 50): Promise<ClosedTrades> {
  const body = decodeClosedTrades(await apiGet('/v1/trades/closed', { query: { limit } }));
  if (body === null) throw new ApiError(502, '/v1/trades/closed', UNREADABLE_BODY);
  return body;
}

/** The wallet's own figures for the strip on S25: open result, free, margin in use. */
export async function getAccount(): Promise<AccountView> {
  const view = decodeAccount(await apiGet('/v1/account'));
  if (view === null) throw new ApiError(502, '/v1/account', UNREADABLE_BODY);
  return view;
}

// ---------------------------------------------------------------------------
// S23: the agent's activity feed
// ---------------------------------------------------------------------------

export async function getAgentActivity(filter: string): Promise<ActivityResponse> {
  const feed = decodeActivity(await apiGet('/v1/agent/activity', { query: { filter } }));
  if (feed === null) throw new ApiError(502, '/v1/agent/activity', UNREADABLE_BODY);
  return feed;
}

/**
 * S22: the mandate form's starting figures and the mandate in force. Every
 * figure is the server's; the approval is fixed at confirm-each (Q18).
 */
export async function getAgentMandate(): Promise<MandateDefaults> {
  return decodeMandate(await apiGet('/v1/agent/mandate'));
}

/**
 * S22's "Coming up": the curated calendar for the default window. Null when
 * the answer does not decode, so the screen says it could not be read rather
 * than drawing a guessed event.
 */
export async function getCalendar(): Promise<CalendarAnswer | null> {
  return decodeCalendar(await apiGet('/v1/calendar'));
}

/** S23: one event card, with its outcomes, past moves and the card code built. */
export async function getAgentEvent(eventId: string): Promise<EventCardResponse> {
  return decodeEventCard(
    await apiGet('/v1/agent/events/{event_id}', { path: { event_id: eventId } }),
  );
}

/** S16: headlines for the covered instruments, newest first, with the move since. */
export async function getNews(): Promise<NewsResponse> {
  return decodeNews(await apiGet('/v1/news'));
}

/** T9: the five research panels for one instrument. */
export async function getResearch(symbol: string): Promise<ResearchResponse> {
  return decodeResearch(await apiGet('/v1/research/{symbol}', { path: { symbol } }));
}

// ---------------------------------------------------------------------------
// T6: the hand-curated week, for the news screen's calendar
// ---------------------------------------------------------------------------

/** One curated event, as the news screen draws it. Times are UTC ISO strings. */
export interface WeekEvent {
  id: string;
  kind: string;
  title: string;
  instruments: string[];
  startsAt: string;
  importance: 'high' | 'medium' | 'low';
  sourceNote: string | null;
  sourceUrl: string | null;
}

export interface WeekCalendar {
  events: WeekEvent[];
  /** "Calendar last updated 2 Nov" once the curator is more than 8 days behind. */
  staleNote: string | null;
  usMarket: { open: boolean; nextOpenAt: string | null; nextCloseAt: string | null };
}

/**
 * The curated calendar from the start of today (IST) to a week ahead.
 *
 * Null when it cannot be read or does not decode: the screen then says the
 * calendar is not available, rather than drawing an empty week that looks
 * like a quiet one.
 */
/**
 * Equity now, from `GET /v1/account`: the paper wallet's own figure, closed
 * trades, fees and funding included. Null when it cannot be read, so a screen
 * leaves the figure out rather than guessing it.
 */
export async function getEquityPaise(): Promise<string | null> {
  try {
    const body = await apiGet('/v1/account');
    const equity =
      typeof body === 'object' && body !== null
        ? (body as { equity_paise?: unknown }).equity_paise
        : undefined;
    return typeof equity === 'number' && Number.isSafeInteger(equity) ? String(equity) : null;
  } catch {
    return null;
  }
}

/** S34 (Z3): the bake-off readout for a date range (YYYY-MM-DD), admins only. */
export async function getBakeoff(from: string, to: string): Promise<BakeoffReadout> {
  return decodeBakeoff(await apiGet('/v1/admin/bakeoff', { query: { from, to } }));
}

export async function getWeekCalendar(now: Date): Promise<WeekCalendar | null> {
  const istMidnight = new Date(now.getTime() + 330 * 60_000);
  istMidnight.setUTCHours(0, 0, 0, 0);
  const from = new Date(istMidnight.getTime() - 330 * 60_000);
  const to = new Date(from.getTime() + 8 * 86_400_000);
  let body: unknown;
  try {
    body = await apiGet('/v1/calendar', {
      query: { from: from.toISOString(), to: to.toISOString() },
    });
  } catch {
    return null;
  }
  const answer = decodeCalendar(body);
  if (answer === null) return null;
  return {
    events: answer.events
      .map((e) => ({
        id: e.id,
        kind: e.kind,
        title: e.title,
        instruments: e.instruments,
        startsAt: e.startsAt.toISOString(),
        importance: e.importance,
        sourceNote: e.sourceNote,
        sourceUrl: e.sourceUrl,
      }))
      .sort((a, b) => a.startsAt.localeCompare(b.startsAt)),
    staleNote: calendarNoteFrom(answer, now) ?? null,
    usMarket: {
      open: answer.usMarket.open,
      nextOpenAt: answer.usMarket.nextOpenAt?.toISOString() ?? null,
      nextCloseAt: answer.usMarket.nextCloseAt?.toISOString() ?? null,
    },
  };
}
