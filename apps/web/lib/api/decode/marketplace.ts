/**
 * S17–S19, from the api's JSON to the screens' types.
 *
 * `strategies.py` and the screens agree about almost everything here, so most
 * of this file is the casing. Two things are worth saying out loud:
 *
 * - **The order arrives decided.** `list_strategies` sorts by robustness, then
 *   the smaller deepest fall, then name, and `decodeMarketplace` keeps that
 *   order. It is not a hint the screen may re-sort: `return` is never a key
 *   (M1), and a browser that sorted by it would quietly turn the screen into a
 *   league table.
 * - **The curve's points arrive pre-scaled**, 0 to 1000 in both directions,
 *   with the deepest fall's indices. The browser draws them; it never divides
 *   rupees to find a pixel, which would be money arithmetic.
 */

import type {
  EquityCurve,
  MarketplaceResponse,
  StrategyCardResponse,
  StrategyRow,
  StrategySection,
  SwitchOnDefaults,
  SwitchOnPreview,
  SwitchedOn,
} from '../../wire/marketplace';
import {
  arrOr,
  bool,
  boolOr,
  int,
  intOr,
  list,
  obj,
  oneOf,
  optText,
  paise,
  raw,
  text,
  type WireObject,
} from '../wire';

const STATUS = ['Candidate', 'Paper', 'Listed', 'Watch', 'Retired'] as const;
const GATE = ['not_run', 'passed', 'did_not_pass', 'stale'] as const;
const LINE_KINDS = ['when', 'then', 'stop', 'target', 'signal_exit', 'time_exit'] as const;
const APPROVAL = ['confirm_each', 'automatic'] as const;

function strategyRow(row: WireObject, path: string): StrategyRow {
  const slug = raw(row.slug, `${path}.slug`);
  return {
    slug,
    name: text(row.name, `${path}.name`),
    instrument: text(row.instrument, `${path}.instrument`),
    status: oneOf(row.status, `${path}.status`, STATUS),
    statusLabel: text(row.status_label, `${path}.status_label`),
    version: int(row.version, `${path}.version`),
    worstMonthPaise: paise(row.worst_month_paise, `${path}.worst_month_paise`),
    deepestFallPaise: paise(row.deepest_fall_paise, `${path}.deepest_fall_paise`),
    returnPaise: paise(row.return_paise, `${path}.return_paise`),
    robustnessLine: text(row.robustness_line, `${path}.robustness_line`),
    trades: int(row.trades, `${path}.trades`),
    robustnessBps: int(row.robustness_bps, `${path}.robustness_bps`),
    blockedReason: optText(row.blocked_reason, `${path}.blocked_reason`),
    ...sectionOf(row.section, slug),
    ...(row.quality_checked === false || row.backtested_only === true
      ? { backtestedOnly: true }
      : {}),
  };
}

/**
 * The api's list does not carry a section yet (docs/research/strategies-2026-11.md
 * names them A and B), so a `section` field is read when it appears and the
 * eight launch strategies are placed by slug until then. Anything else is
 * unsectioned. Assumption: remove the slug table once the api sends the field.
 */
const LAUNCH_SECTION: Record<string, StrategySection> = {
  'gold-trend-quick-exit': 'bots',
  'gold-ema-trend': 'bots',
  'gold-hourly-breakout': 'bots',
  'apple-pullback-hourly': 'bots',
  'gold-trend-two-horizons': 'desk',
  'apple-rsi-dip-hourly': 'desk',
  'gold-momentum-30d': 'desk',
  'apple-overnight': 'desk',
};

function sectionOf(value: unknown, slug: string): { section?: StrategySection } {
  const v = typeof value === 'string' ? value.trim().toLowerCase() : '';
  if (v === 'a' || v === 'bots') return { section: 'bots' };
  if (v === 'b' || v === 'desk') return { section: 'desk' };
  const bySlug = Object.hasOwn(LAUNCH_SECTION, slug) ? LAUNCH_SECTION[slug] : undefined;
  return bySlug === undefined ? {} : { section: bySlug };
}

export function decodeMarketplace(value: unknown): MarketplaceResponse {
  const body = obj(value, 'strategies');
  return {
    strategies: list(body.strategies, 'strategies.strategies', strategyRow),
    note: optText(body.note, 'strategies.note'),
  };
}

function equityCurve(value: unknown, path: string): EquityCurve {
  const row = obj(value, path);
  return {
    points: list(row.points, `${path}.points`, (point, where) => ({
      x: int(point.x, `${where}.x`),
      y: int(point.y, `${where}.y`),
    })),
    deepestFallFrom: intOr(row.deepest_fall_from, `${path}.deepest_fall_from`, 0),
    deepestFallTo: intOr(row.deepest_fall_to, `${path}.deepest_fall_to`, 0),
    caption: text(row.caption, `${path}.caption`),
  };
}

export function decodeStrategyCard(value: unknown): StrategyCardResponse {
  const body = obj(value, 'strategy');
  const replicates = obj(body.replicates, 'strategy.replicates');
  return {
    slug: raw(body.slug, 'strategy.slug'),
    name: text(body.name, 'strategy.name'),
    instrument: text(body.instrument, 'strategy.instrument'),
    version: int(body.version, 'strategy.version'),
    status: oneOf(body.status, 'strategy.status', STATUS),
    statusLabel: text(body.status_label, 'strategy.status_label'),
    paperNote: optText(body.paper_note, 'strategy.paper_note'),
    rules: list(body.rules, 'strategy.rules', (row, path) => ({
      kind: oneOf(row.kind, `${path}.kind`, LINE_KINDS),
      text: text(row.text, `${path}.text`),
    })),
    replicates: {
      idea: text(replicates.idea, 'strategy.replicates.idea'),
      url: raw(replicates.url, 'strategy.replicates.url'),
    },
    referenceLine: text(body.reference_line, 'strategy.reference_line'),
    worstMonthPaise: paise(body.worst_month_paise, 'strategy.worst_month_paise'),
    deepestFallPaise: paise(body.deepest_fall_paise, 'strategy.deepest_fall_paise'),
    returnPaise: paise(body.return_paise, 'strategy.return_paise'),
    gateStatus: oneOf(body.gate_status, 'strategy.gate_status', GATE),
    robustnessLines: arrOr(body.robustness_lines, 'strategy.robustness_lines').map((line, i) =>
      text(line, `strategy.robustness_lines[${i}]`),
    ),
    curve: equityCurve(body.curve, 'strategy.curve'),
    trades: int(body.trades, 'strategy.trades'),
    period: text(body.period, 'strategy.period'),
    feesPaise: paise(body.fees_paise, 'strategy.fees_paise'),
    fundingPaise: paise(body.funding_paise, 'strategy.funding_paise'),
    slippagePaise: paise(body.slippage_paise, 'strategy.slippage_paise'),
    notes: arrOr(body.notes, 'strategy.notes').map((note, i) => text(note, `strategy.notes[${i}]`)),
    stamp: text(body.stamp, 'strategy.stamp'),
    pastResultsLine: text(body.past_results_line, 'strategy.past_results_line'),
    canSwitchOn: bool(body.can_switch_on, 'strategy.can_switch_on'),
    switchOnReason: optText(body.switch_on_reason, 'strategy.switch_on_reason'),
  };
}

/**
 * `GET /v1/strategies/{slug}/switch-on`, and `GET /v1/rules/{rule_id}/switch-on`.
 *
 * Spec 08's "Run on paper" is this same step (S19), so one of his own rules
 * comes back in the same shape with `rule_id` where a strategy has `slug`. The
 * id is what the form sends back on every re-price, which is why both land in
 * the one field; the form is told its own path separately.
 */
export function decodeSwitchOnDefaults(value: unknown): SwitchOnDefaults {
  const body = obj(value, 'switch_on');
  return {
    slug: raw(body.slug ?? body.rule_id, 'switch_on.slug'),
    name: text(body.name, 'switch_on.name'),
    instrument: text(body.instrument, 'switch_on.instrument'),
    version: int(body.version, 'switch_on.version'),
    budgetPaise: paise(body.budget_paise, 'switch_on.budget_paise'),
    maxBudgetPaise: paise(body.max_budget_paise, 'switch_on.max_budget_paise'),
    perTradePaise: paise(body.per_trade_paise, 'switch_on.per_trade_paise'),
    perTradeCapPaise: paise(body.per_trade_cap_paise, 'switch_on.per_trade_cap_paise'),
    dailyLossPaise: paise(body.daily_loss_paise, 'switch_on.daily_loss_paise'),
    dailyLossCapPaise: paise(body.daily_loss_cap_paise, 'switch_on.daily_loss_cap_paise'),
    totalLossPaise: paise(body.total_loss_paise, 'switch_on.total_loss_paise'),
    worstDayPaise: paise(body.worst_day_paise, 'switch_on.worst_day_paise'),
    expiryDays: int(body.expiry_days, 'switch_on.expiry_days'),
    automaticUnlocked: boolOr(body.automatic_unlocked, 'switch_on.automatic_unlocked', false),
    automaticNote: text(body.automatic_note, 'switch_on.automatic_note'),
  };
}

/**
 * The re-priced form (S19).
 *
 * `automatic_unlocked` and `automatic_note` are optional here: when an answer
 * leaves them out, the form keeps the ones the defaults route gave it.
 */
export function decodeSwitchOnPreview(value: unknown): SwitchOnPreview {
  const body = obj(value, 'preview');
  return {
    // A rule's switch-on answers `rule_id` where a strategy's answers `slug`.
    slug: raw(body.slug ?? body.rule_id, 'preview.slug'),
    instrument: text(body.instrument, 'preview.instrument'),
    version: int(body.version, 'preview.version'),
    budgetPaise: paise(body.budget_paise, 'preview.budget_paise'),
    perTradePaise: paise(body.per_trade_paise, 'preview.per_trade_paise'),
    perTradeCapPaise: paise(body.per_trade_cap_paise, 'preview.per_trade_cap_paise'),
    dailyLossPaise: paise(body.daily_loss_paise, 'preview.daily_loss_paise'),
    dailyLossCapPaise: paise(body.daily_loss_cap_paise, 'preview.daily_loss_cap_paise'),
    totalLossPaise: paise(body.total_loss_paise, 'preview.total_loss_paise'),
    worstDayPaise: paise(body.worst_day_paise, 'preview.worst_day_paise'),
    approval: oneOf(body.approval, 'preview.approval', APPROVAL),
    automaticUnlocked: boolOr(body.automatic_unlocked, 'preview.automatic_unlocked', false),
    automaticNote: optText(body.automatic_note, 'preview.automatic_note'),
    expiryDays: int(body.expiry_days, 'preview.expiry_days'),
    allowed: bool(body.allowed, 'preview.allowed'),
    blockReason: optText(body.block_reason, 'preview.block_reason'),
  };
}

/**
 * The `confirm: true` answer. The run id is the proof: without one nothing was
 * switched on, and this throws rather than letting a message stand in for it.
 * A rule's run answers the same way with `rule_run_id` or `run_id`.
 */
export function decodeSwitchedOn(value: unknown): SwitchedOn {
  const body = obj(value, 'switched_on');
  return {
    runId: raw(body.run_id ?? body.rule_run_id, 'switched_on.run_id'),
    message: text(body.message, 'switched_on.message'),
  };
}
