/**
 * S27–S32, from the api's JSON to the screens' types.
 *
 * Every snake_case key in the trust domain is named exactly once, here. No page
 * and no component reads a wire key, so renaming one is a change to this file
 * and nothing else.
 *
 * Rupees come in as JSON integers and leave as `Paise` strings; `wire.paise`
 * is the only conversion and says why. Display strings go through `wire.text`,
 * which scrubs a feed name (rule 9).
 */

import type {
  AccessLogRow,
  AlertOpened,
  AlertRow,
  DaySummary,
  AlertsResponse,
  ExportResponse,
  GuardState,
  LimitsResponse,
  LimitsToday,
  MeSettingsResponse,
  PausedUntil,
  PaperAccountResponse,
  PaperAccountSettings,
  QuietHours,
  RunAutonomy,
  SignedLimit,
  StopMove,
  TraceSection,
  TradingStatusResponse,
  WhyResponse,
} from '../../wire/trust';
import {
  arrOr,
  bool,
  boolOr,
  int,
  intOr,
  list,
  nullableText,
  obj,
  oneOf,
  optPaise,
  optRaw,
  optText,
  paise,
  raw,
  text,
  type WireObject,
} from '../wire';

// ---------------------------------------------------------------------------
// Quiet hours: `start`/`end` on the wire, `from`/`to` on the screen
// ---------------------------------------------------------------------------

export function decodeQuietHours(value: unknown, path = 'quiet_hours'): QuietHours {
  const row = obj(value, path);
  return { from: raw(row.start, `${path}.start`), to: raw(row.end, `${path}.end`) };
}

function optQuietHours(value: unknown, path: string): QuietHours | null {
  return value === undefined || value === null ? null : decodeQuietHours(value, path);
}

// ---------------------------------------------------------------------------
// S27: limits
// ---------------------------------------------------------------------------

function pausedUntil(value: unknown, path: string): PausedUntil {
  const row = obj(value, path);
  return {
    reason: text(row.reason, `${path}.reason`),
    until: nullableText(row.until, `${path}.until`),
  };
}

function signedLimit(row: WireObject, path: string): SignedLimit {
  return {
    id: optRaw(row.id, `${path}.id`),
    label: text(row.label, `${path}.label`),
    note: text(row.note, `${path}.note`),
    tightenable: boolOr(row.tightenable, `${path}.tightenable`, true),
    paise: optPaise(row.paise, `${path}.paise`),
    tightenMin:
      row.tighten_min === undefined || row.tighten_min === null
        ? undefined
        : String(int(row.tighten_min, `${path}.tighten_min`)),
    value: optText(row.value, `${path}.value`),
  };
}

function guard(row: WireObject, path: string): GuardState {
  return {
    id: raw(row.id, `${path}.id`),
    name: text(row.name, `${path}.name`),
    description: text(row.description, `${path}.description`),
    state: oneOf(row.state, `${path}.state`, ['armed', 'active'] as const),
    activeNote: optText(row.active_note, `${path}.active_note`),
  };
}

/** What a strategy or rule run says about itself. Absent on the agent and on an older api. */
function runStatusFields(row: WireObject, path: string): Partial<RunAutonomy> {
  const last = row.last_signal;
  const waiting = row.waiting;
  const out: Partial<RunAutonomy> = {
    modeLabel: optText(row.mode_label, `${path}.mode_label`),
    checkLine: optText(row.check_line, `${path}.check_line`),
    endsAt: optRaw(row.ends_at, `${path}.ends_at`) ?? null,
    ended: boolOr(row.ended, `${path}.ended`, false),
  };
  if (last !== undefined && last !== null) {
    const signal = obj(last, `${path}.last_signal`);
    out.lastSignal = {
      at: raw(signal.at, `${path}.last_signal.at`),
      line: text(signal.line, `${path}.last_signal.line`),
    };
  }
  if (waiting !== undefined && waiting !== null) {
    const ask = obj(waiting, `${path}.waiting`);
    out.waiting = {
      signalId: raw(ask.signal_id, `${path}.waiting.signal_id`),
      until: raw(ask.until, `${path}.waiting.until`),
    };
  }
  return out;
}

function run(row: WireObject, path: string): RunAutonomy {
  const kind = oneOf(row.kind, `${path}.kind`, ['strategy', 'rules', 'agent'] as const);
  return {
    id: raw(row.id, `${path}.id`),
    name: text(row.name, `${path}.name`),
    kind,
    instrument: text(row.instrument, `${path}.instrument`),
    // D14: his choice for a strategy or a rule. D8 and Q18: the agent always
    // asks, so an agent run that says anything else is not readable.
    approval:
      kind === 'agent'
        ? oneOf(row.approval, `${path}.approval`, ['confirm_each'] as const)
        : oneOf(row.approval, `${path}.approval`, ['confirm_each', 'automatic'] as const),
    approvalNote: optText(row.approval_note, `${path}.approval_note`),
    confirmedTrades: int(row.confirmed_trades, `${path}.confirmed_trades`),
    confirmedTradesNeeded: int(row.confirmed_trades_needed, `${path}.confirmed_trades_needed`),
    cleanDays: int(row.clean_days, `${path}.clean_days`),
    cleanDaysNeeded: int(row.clean_days_needed, `${path}.clean_days_needed`),
    // Absent on an agent run on purpose: it always asks, and `approval_note`
    // is what the screen shows instead.
    automaticAvailable: boolOr(row.automatic_available, `${path}.automatic_available`, false),
    paused:
      row.paused === undefined || row.paused === null
        ? undefined
        : pausedUntil(row.paused, `${path}.paused`),
    missedCards: intOr(row.missed_cards, `${path}.missed_cards`, 0),
    ...(kind === 'agent' ? {} : runStatusFields(row, path)),
  };
}

export function decodeLimits(value: unknown): LimitsResponse {
  const body = obj(value, 'limits');
  return {
    pausedBanner:
      body.paused_banner === undefined || body.paused_banner === null
        ? undefined
        : pausedUntil(body.paused_banner, 'limits.paused_banner'),
    accountLimits: list(body.account_limits, 'limits.account_limits', signedLimit),
    guards: list(body.guards, 'limits.guards', guard),
    runs: list(body.runs, 'limits.runs', run),
    tightenOnlyNote: text(body.tighten_only_note, 'limits.tighten_only_note'),
    today: body.today === undefined || body.today === null ? undefined : limitsToday(body.today),
    tightenedAt: nullableText(body.tightened_at, 'limits.tightened_at'),
  };
}

function limitsToday(value: unknown): LimitsToday {
  const t = obj(value, 'limits.today');
  return {
    lossPaise: paise(t.loss_paise, 'limits.today.loss_paise'),
    accountLossPaise: paise(t.account_loss_paise, 'limits.today.account_loss_paise'),
    totalLossPaise: paise(t.total_loss_paise, 'limits.today.total_loss_paise'),
    openPositions: int(t.open_positions, 'limits.today.open_positions'),
    entriesToday: int(t.entries_today, 'limits.today.entries_today'),
    resetsAt: raw(t.resets_at, 'limits.today.resets_at'),
  };
}

// ---------------------------------------------------------------------------
// S28: the trace
// ---------------------------------------------------------------------------

function section(row: WireObject, path: string): TraceSection {
  return {
    title: text(row.title, `${path}.title`),
    lines: arrOr(row.lines, `${path}.lines`).map((line, i) => text(line, `${path}.lines[${i}]`)),
  };
}

function priceOrNull(value: unknown, path: string): string | null {
  if (value === undefined || value === null || value === '') return null;
  if (typeof value === 'number' && Number.isFinite(value)) return String(value);
  return raw(value, path);
}

function stopMove(row: WireObject, path: string): StopMove {
  return {
    at: raw(row.at, `${path}.at`),
    fromPrice: priceOrNull(row.from_price, `${path}.from_price`),
    toPrice: priceOrNull(row.to_price, `${path}.to_price`),
    previousAtRiskPaise:
      optPaise(row.previous_at_risk_paise, `${path}.previous_at_risk_paise`) ?? null,
    atRiskPaise: optPaise(row.at_risk_paise, `${path}.at_risk_paise`) ?? null,
    verdict: oneOf(row.verdict, `${path}.verdict`, ['passed', 'refused'] as const),
  };
}

export function decodeWhy(value: unknown): WhyResponse {
  const body = obj(value, 'why');
  const result = body.result_paise;
  return {
    orderId: raw(body.order_id, 'why.order_id'),
    causeRecorded: bool(body.cause_recorded, 'why.cause_recorded'),
    mode: raw(body.mode, 'why.mode'),
    resultPaise: result === undefined || result === null ? null : paise(result, 'why.result_paise'),
    sections: list(body.sections, 'why.sections', section),
    stopMoves: list(body.stop_moves, 'why.stop_moves', stopMove),
  };
}

// ---------------------------------------------------------------------------
// S29-S30: alerts
// ---------------------------------------------------------------------------

function alert(row: WireObject, path: string): AlertRow {
  return {
    id: raw(row.id, `${path}.id`),
    kind: raw(row.kind, `${path}.kind`),
    severity: oneOf(row.severity, `${path}.severity`, ['normal', 'critical'] as const),
    title: text(row.title, `${path}.title`),
    body: text(row.body, `${path}.body`),
    at: raw(row.at, `${path}.at`),
    read: bool(row.read, `${path}.read`),
    held: bool(row.held, `${path}.held`),
    // `link` on the wire, `href` on the screen: a plain page path, never an
    // endpoint that changes anything (rule 15, and `alerts.valid_deep_link`).
    href: optRaw(row.link, `${path}.link`),
  };
}

export function decodeAlerts(value: unknown): AlertsResponse {
  const body = obj(value, 'alerts');
  return {
    rows: list(body.alerts, 'alerts.alerts', alert),
    unread: intOr(body.unread, 'alerts.unread', 0),
    heldNote: optText(body.held_note, 'alerts.held_note'),
    paused: boolOr(body.paused, 'alerts.paused', false),
  };
}

/** One alert, opened: the api marks it read and says where it goes. */
export function decodeAlertOpened(value: unknown): AlertOpened {
  const body = obj(value, 'alert');
  return { ...alert(body, 'alert'), open: optRaw(body.open, 'alert.open') };
}

// ---------------------------------------------------------------------------
// C3: the daily summary, as stored
// ---------------------------------------------------------------------------

export function decodeSummary(value: unknown): DaySummary {
  const body = obj(value, 'summary');
  return {
    tradingDay: raw(body.trading_day, 'summary.trading_day'),
    closedCount: int(body.closed_count, 'summary.closed_count'),
    netPaise: paise(body.net_paise, 'summary.net_paise'),
    trades: list(body.trades, 'summary.trades', (row, path) => ({
      orderId: raw(row.order_id, `${path}.order_id`),
      instrument: text(row.instrument, `${path}.instrument`),
      direction: text(row.direction, `${path}.direction`),
      netPaise: paise(row.net_paise, `${path}.net_paise`),
    })),
    open: list(body.open, 'summary.open', (row, path) => ({
      instrument: text(row.instrument, `${path}.instrument`),
      side: text(row.side, `${path}.side`),
      protected: bool(row.protected, `${path}.protected`),
      unrealisedPaise:
        row.unrealised_paise === null || row.unrealised_paise === undefined
          ? null
          : paise(row.unrealised_paise, `${path}.unrealised_paise`),
    })),
    openCount: int(body.open_count, 'summary.open_count'),
    unprotectedCount: int(body.unprotected_count, 'summary.unprotected_count'),
  };
}

// ---------------------------------------------------------------------------
// S32: settings, in four pieces
// ---------------------------------------------------------------------------

function paperAccountSettings(value: unknown, path: string): PaperAccountSettings {
  const row = obj(value, path);
  const allowed = obj(row.allowed, `${path}.allowed`);
  return {
    startingPaise: paise(row.starting_paise, `${path}.starting_paise`),
    startingLabel: text(row.starting_label, `${path}.starting_label`),
    defaultRiskPaise: paise(row.default_risk_paise, `${path}.default_risk_paise`),
    resetCount: intOr(row.reset_count, `${path}.reset_count`, 0),
    allowed: {
      minPaise: paise(allowed.min_paise, `${path}.allowed.min_paise`),
      maxPaise: paise(allowed.max_paise, `${path}.allowed.max_paise`),
      stepPaise: paise(allowed.step_paise, `${path}.allowed.step_paise`),
    },
  };
}

export function decodeMeSettings(value: unknown): MeSettingsResponse {
  const body = obj(value, 'me_settings');
  return {
    paperAccount:
      body.paper_account === undefined || body.paper_account === null
        ? null
        : paperAccountSettings(body.paper_account, 'me_settings.paper_account'),
    decide: nullableText(body.decide, 'me_settings.decide'),
    quietHours: optQuietHours(body.quiet_hours, 'me_settings.quiet_hours'),
    sessions: list(body.sessions, 'me_settings.sessions', (row, path) => ({
      id: raw(row.id, `${path}.id`),
      device: text(row.device, `${path}.device`),
      signedInAt: raw(row.signed_in_at, `${path}.signed_in_at`),
      current: bool(row.current, `${path}.current`),
    })),
    devices: list(body.devices, 'me_settings.devices', (row, path) => ({
      id: raw(row.id, `${path}.id`),
      device: text(row.device, `${path}.device`),
    })),
    termsVersion: raw(body.terms_version, 'me_settings.terms_version'),
  };
}

export function decodeAccessLog(value: unknown): AccessLogRow[] {
  const body = obj(value, 'access_log');
  return list(body.entries, 'access_log.entries', (row, path) => ({
    at: raw(row.at, `${path}.at`),
    who: text(row.who, `${path}.who`),
    what: text(row.what, `${path}.what`),
    why: text(row.why, `${path}.why`),
  }));
}

export function decodePaperAccount(value: unknown): PaperAccountResponse {
  const body = obj(value, 'paper_account');
  return {
    startingPaise: paise(body.starting_paise, 'paper_account.starting_paise'),
    defaultRiskPaise: paise(body.default_risk_paise, 'paper_account.default_risk_paise'),
    resetCount: intOr(body.reset_count, 'paper_account.reset_count', 0),
  };
}

export function decodeExport(value: unknown): ExportResponse {
  const body = obj(value, 'export');
  return {
    taxNote: text(body.tax_note, 'export.tax_note'),
    openNote: optText(body.open_note, 'export.open_note'),
  };
}

export function decodeTradingStatus(value: unknown): TradingStatusResponse {
  const body = obj(value, 'trading_status');
  return {
    paused: bool(body.paused, 'trading_status.paused'),
    banner: nullableText(body.banner, 'trading_status.banner'),
    message: nullableText(body.message, 'trading_status.message'),
  };
}
