/**
 * The agent's three reads, decoded without trust: the activity feed (S23),
 * the mandate (S22) and one event card (S23).
 *
 * The feed's rows carry no id and an ISO time; this gives each a stable key and
 * shows the time in India. A row of a kind this screen does not know, or one
 * with a link that does not stay inside the app, makes the whole feed "not
 * known" rather than a feed with a hole in it.
 */

import { formatIstTime } from '../../time';
import type {
  ActivityKind,
  ActivityResponse,
  EventCardResponse,
  EventKind,
  MandateCurrent,
  MandateDefaults,
  MandatePreview,
  MandateSigned,
  Proposal,
} from '../../wire/agent';
import {
  arr,
  bool,
  costParts,
  int,
  list,
  nullableText,
  obj,
  oneOf,
  optOneOf,
  optPaise,
  optRaw,
  optText,
  paise,
  raw,
  text,
} from '../wire';

type Rec = Record<string, unknown>;

function rec(value: unknown): Rec | null {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Rec)
    : null;
}

const KINDS: readonly ActivityKind[] = ['proposed', 'rejected', 'placed', 'event_card', 'noop'];
const FILTER_IDS = ['all', 'proposals', 'blocks', 'orders'] as const;

export function decodeActivity(body: unknown): ActivityResponse | null {
  const r = rec(body);
  if (r === null || !Array.isArray(r.rows) || !Array.isArray(r.filters)) return null;
  if (typeof r.empty_note !== 'string') return null;

  const filters: ActivityResponse['filters'] = [];
  for (const item of r.filters) {
    const f = rec(item);
    const id = FILTER_IDS.find((candidate) => candidate === f?.id);
    if (f === null || id === undefined || typeof f.label !== 'string') return null;
    filters.push({ id, label: f.label });
  }

  const rows: ActivityResponse['rows'] = [];
  for (let index = 0; index < r.rows.length; index += 1) {
    const row = rec(r.rows[index]);
    if (row === null) return null;
    const kind = KINDS.find((candidate) => candidate === row.kind);
    const when = typeof row.at === 'string' ? new Date(row.at) : null;
    if (kind === undefined || when === null || Number.isNaN(when.getTime())) return null;
    if (typeof row.text !== 'string' || row.text === '') return null;
    const href = row.href;
    if (
      href !== null &&
      href !== undefined &&
      (typeof href !== 'string' || !href.startsWith('/'))
    ) {
      return null;
    }
    const count = row.count;
    if (
      count !== null &&
      count !== undefined &&
      !(Number.isSafeInteger(count) && (count as number) >= 0)
    ) {
      return null;
    }
    rows.push({
      id: `${String(row.at)}#${index}`,
      kind,
      at: `${formatIstTime(when)} IST`,
      text: row.text,
      href: typeof href === 'string' ? href : undefined,
      count: typeof count === 'number' ? count : undefined,
    });
  }
  return { rows, emptyNote: r.empty_note, filters };
}

// --- S22: the mandate ----------------------------------------------------------

const EVENT_KINDS: readonly EventKind[] = ['FOMC', 'CPI', 'JOBS', 'EIA', 'OPEC', 'RBI', 'EARNINGS'];

/**
 * The api's market names (`fortitude_agent.proposals.DISPLAY_NAMES`). A ticker
 * the screen does not know is shown as sent rather than dropped; the server
 * only ever sends the eight beta markets.
 */
const MARKET_NAMES: Readonly<Record<string, string>> = {
  XAUTUSD: 'Gold',
  SLVONUSD: 'Silver',
  OILUSD: 'Oil',
  QQQX: 'Nasdaq 100',
  SPYX: 'S&P 500',
  NVDAX: 'Nvidia',
  TSLAX: 'Tesla',
  AAPLX: 'Apple',
};

export function marketName(symbol: string): string {
  return MARKET_NAMES[symbol] ?? symbol;
}

function strings(value: unknown, path: string): string[] {
  return arr(value, path).map((item, i) => raw(item, `${path}[${i}]`));
}

function current(value: unknown): MandateCurrent | null {
  if (value === null || value === undefined) return null;
  const c = obj(value, 'mandate.current');
  return {
    status: raw(c.status, 'mandate.current.status'),
    version: int(c.version, 'mandate.current.version'),
    signedAt: optRaw(c.signed_at, 'mandate.current.signed_at') ?? null,
    expiresAt: optRaw(c.expires_at, 'mandate.current.expires_at') ?? null,
    eventTypes: strings(c.event_types, 'mandate.current.event_types'),
    instruments: strings(c.instruments, 'mandate.current.instruments'),
    budgetPaise: optPaise(c.budget_paise, 'mandate.current.budget_paise') ?? null,
    perTradePaise: optPaise(c.per_trade_paise, 'mandate.current.per_trade_paise') ?? null,
    dailyLossPaise: optPaise(c.daily_loss_paise, 'mandate.current.daily_loss_paise') ?? null,
    totalLossPaise: optPaise(c.total_loss_paise, 'mandate.current.total_loss_paise') ?? null,
    maxLeverage: optInt(c.max_leverage, 'mandate.current.max_leverage'),
    openPositions: optInt(c.open_positions, 'mandate.current.open_positions'),
    tradesPerDay: optInt(c.trades_per_day, 'mandate.current.trades_per_day'),
  };
}

function optInt(value: unknown, path: string): number | null {
  return value === null || value === undefined ? null : int(value, path);
}

/**
 * `GET /v1/agent/mandate`. Throws on a shape it does not know.
 *
 * The api sends a fixed confirm-each approval value; it is not read, because
 * there is nothing to choose (Q18) and a field here would be a toggle waiting
 * to be built.
 */
export function decodeMandate(value: unknown): MandateDefaults {
  const b = obj(value, 'mandate');
  return {
    eventTypes: list(arr(b.event_types, 'mandate.event_types'), 'mandate.event_types', (t, p) => ({
      kind: oneOf(t.kind, `${p}.kind`, EVENT_KINDS),
      name: text(t.name, `${p}.name`),
      description: text(t.description, `${p}.description`),
      defaultInstruments: strings(t.default_instruments, `${p}.default_instruments`),
    })),
    instruments: list(arr(b.instruments, 'mandate.instruments'), 'mandate.instruments', (i, p) => ({
      id: raw(i.id, `${p}.id`),
      name: text(i.name, `${p}.name`),
    })),
    budgetPaise: paise(b.budget_paise, 'mandate.budget_paise'),
    maxBudgetPaise: paise(b.max_budget_paise, 'mandate.max_budget_paise'),
    perTradePaise: paise(b.per_trade_paise, 'mandate.per_trade_paise'),
    dailyLossPaise: paise(b.daily_loss_paise, 'mandate.daily_loss_paise'),
    totalLossPaise: paise(b.total_loss_paise, 'mandate.total_loss_paise'),
    maxLeverage: int(b.max_leverage, 'mandate.max_leverage'),
    openPositions: int(b.open_positions, 'mandate.open_positions'),
    tradesPerDay: int(b.trades_per_day, 'mandate.trades_per_day'),
    expiryDays: int(b.expiry_days, 'mandate.expiry_days'),
    approvalNote: text(b.approval_note, 'mandate.approval_note'),
    cannotDo: strings(b.cannot_do, 'mandate.cannot_do').map((line, i) =>
      text(line, `mandate.cannot_do[${i}]`),
    ),
    nextEventNote: optText(b.next_event_note, 'mandate.next_event_note'),
    blockReason: optText(b.block_reason, 'mandate.block_reason'),
    current: current(b.current),
  };
}

/** The `confirm: false` answer: figures and a verdict, nothing signed. */
export function decodeMandatePreview(value: unknown): MandatePreview {
  const b = obj(value, 'preview');
  return {
    budgetPaise: paise(b.budget_paise, 'preview.budget_paise'),
    perTradePaise: paise(b.per_trade_paise, 'preview.per_trade_paise'),
    dailyLossPaise: paise(b.daily_loss_paise, 'preview.daily_loss_paise'),
    totalLossPaise: paise(b.total_loss_paise, 'preview.total_loss_paise'),
    worstDayPaise: paise(b.worst_day_paise, 'preview.worst_day_paise'),
    expiryDays: int(b.expiry_days, 'preview.expiry_days'),
    allowed: bool(b.allowed, 'preview.allowed'),
    blockReason: optText(b.block_reason, 'preview.block_reason'),
  };
}

/** The `confirm: true` answer. Without a version, nothing was signed. */
export function decodeMandateSigned(value: unknown): MandateSigned {
  const b = obj(value, 'signed');
  return {
    version: int(b.version, 'signed.version'),
    message: text(b.message, 'signed.message'),
  };
}

// --- S23: one event card -------------------------------------------------------

const PROPOSAL_KINDS = ['hedge', 'trade', 'nothing'] as const;
const INVALIDATION_KINDS = ['price_cross', 'time', 'event_result'] as const;
const SLOTS = ['event_24h', 'event_2h'] as const;
const SIDES = ['buy', 'sell'] as const;

/**
 * `GET /v1/agent/events/{id}`. Throws on a shape it does not know.
 *
 * The card's money (most you can lose, what it makes at the target, the daily
 * cost to hold) arrives inside the api's `proposal`. It is lifted onto the
 * event, beside the card code built, so the `Proposal` itself stays words only
 * (A3): no size, no leverage, no paise.
 */
export function decodeEventCard(value: unknown): EventCardResponse {
  const b = obj(value, 'event');
  const instruments =
    b.instruments === undefined || b.instruments === null
      ? []
      : strings(b.instruments, 'event.instruments');
  const base: EventCardResponse = {
    id: raw(b.id, 'event.id'),
    name: text(b.name, 'event.name'),
    kind: oneOf(b.kind, 'event.kind', EVENT_KINDS),
    atIst: text(b.at_ist, 'event.at_ist'),
    countdown: text(b.countdown, 'event.countdown'),
    slot: optOneOf(b.slot, 'event.slot', SLOTS) ?? null,
    instrument: instruments.map(marketName).join(', '),
    outcomes: list(arr(b.outcomes, 'event.outcomes'), 'event.outcomes', (o, p) => ({
      id: raw(o.id, `${p}.id`),
      text: text(o.text, `${p}.text`),
      typicalImpact: costParts(o.typical_impact, `${p}.typical_impact`),
      worstImpact: costParts(o.worst_impact, `${p}.worst_impact`),
    })),
    pastMoves: text(b.past_moves, 'event.past_moves'),
    pastMovesTooFew: bool(b.past_moves_too_few, 'event.past_moves_too_few'),
    hisEventTrades: nullableText(b.his_event_trades, 'event.his_event_trades'),
    wallets: list(b.wallets, 'event.wallets', (w, p) => {
      const source = optText(w.source, `${p}.source`);
      const at = optText(w.at, `${p}.at`);
      return {
        text: text(w.text, `${p}.text`),
        ...(source === undefined ? {} : { source }),
        ...(at === undefined ? {} : { at }),
      };
    }),
    proposal: null,
  };
  const nothingNote = optText(b.nothing_note, 'event.nothing_note');
  if (nothingNote !== undefined) base.nothingNote = nothingNote;
  const ignored = optText(b.ignored_instruction, 'event.ignored_instruction');
  if (ignored !== undefined) base.ignoredInstruction = ignored;
  if (b.proposal === null || b.proposal === undefined) return base;

  const q = obj(b.proposal, 'event.proposal');
  const symbol = raw(q.instrument, 'event.proposal.instrument');
  const side = oneOf(q.side, 'event.proposal.side', SIDES);
  const proposal: Proposal = {
    kind: oneOf(q.kind, 'event.proposal.kind', PROPOSAL_KINDS),
    instrument: marketName(symbol),
    side,
    thesis: text(q.thesis, 'event.proposal.thesis'),
    forIt: text(q.for_it, 'event.proposal.for_it'),
    againstIt: text(q.against_it, 'event.proposal.against_it'),
    invalidation: text(q.invalidation, 'event.proposal.invalidation'),
    invalidationKind:
      optOneOf(q.invalidation_kind, 'event.proposal.invalidation_kind', INVALIDATION_KINDS) ??
      'price_cross',
    cardId: raw(q.card_id, 'event.proposal.card_id'),
  };
  if (q.reduce_only === true) {
    proposal.reduceOnlyNote = 'This only closes or shrinks a trade you already hold.';
  }
  const out: EventCardResponse = {
    ...base,
    proposal,
    cardTitle: `${side === 'buy' ? 'Buy' : 'Sell'} ${marketName(symbol)}`,
    cardSubtitle: 'Suggested by your agent',
  };
  const maxLoss = optPaise(q.max_loss_paise, 'event.proposal.max_loss_paise');
  if (maxLoss !== undefined) out.maxLossPaise = maxLoss;
  const maxGain = optPaise(q.max_gain_paise, 'event.proposal.max_gain_paise');
  if (maxGain !== undefined) out.maxGainPaise = maxGain;
  const hold = optPaise(q.cost_to_hold_paise_per_day, 'event.proposal.cost_to_hold');
  if (hold !== undefined) out.costToHoldPaisePerDay = hold;
  if (q.expires_in_seconds !== undefined && q.expires_in_seconds !== null) {
    out.expiresInSeconds = int(q.expires_in_seconds, 'event.proposal.expires_in_seconds');
  }
  return out;
}
