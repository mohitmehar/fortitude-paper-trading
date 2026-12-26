/**
 * Stand-in responses for S17–S19, in the api's shape.
 *
 * These are **encoded from `lib/fixtures/marketplace.ts`** rather than written
 * out again. The marketplace figures are long - eight strategies, a card each,
 * an equity curve each - and two hand-kept copies of them would drift. So the
 * fixture stays the single source of the figures and this module is the inverse
 * of `lib/api/decode/marketplace.ts`: camelCase and `Paise` strings in,
 * snake_case and integer paise out, exactly as `strategies.py` sends them.
 *
 * That makes the pair testable in a way a hand-written document is not:
 * `tests/marketplace.test.tsx` decodes what this encodes and checks it comes
 * back the same, so a field one side renames and the other does not is a
 * failing test rather than an `undefined` on a screen.
 *
 * `lib/server/` is the one place in the web app allowed to work in rupees,
 * because it stands in for the api.
 */

import {
  marketplace,
  strategyCard,
  switchOnDefaults,
  visibleSlugs,
} from '../../fixtures/marketplace';
import { switchOnPreview, type SwitchOnInput } from '../switch-on';
import type {
  CurvePoint,
  EquityCurve,
  RuleLine,
  StrategyCardResponse,
  StrategyRow,
  SwitchOnDefaults,
} from '../../wire/marketplace';

/** `Paise` is an integer string; the api sends the integer. */
function n(paise: string): number {
  return Number.parseInt(paise, 10);
}

function row(strategy: StrategyRow): unknown {
  return {
    slug: strategy.slug,
    name: strategy.name,
    instrument: strategy.instrument,
    status: strategy.status,
    status_label: strategy.statusLabel,
    version: strategy.version,
    worst_month_paise: n(strategy.worstMonthPaise),
    deepest_fall_paise: n(strategy.deepestFallPaise),
    return_paise: n(strategy.returnPaise),
    robustness_line: strategy.robustnessLine,
    trades: strategy.trades,
    robustness_bps: strategy.robustnessBps,
  };
}

/**
 * `GET /v1/strategies`, **already in the server's order**: robustness, then the
 * smaller deepest fall, then name. Return is never a key (M1), and the screen
 * renders what arrives.
 */
export function marketplaceDocument(): unknown {
  const data = marketplace();
  return {
    strategies: data.strategies.map(row),
    ...(data.note === undefined ? {} : { note: data.note }),
  };
}

function curve(equity: EquityCurve): unknown {
  return {
    points: equity.points.map((point: CurvePoint) => ({ x: point.x, y: point.y })),
    deepest_fall_from: equity.deepestFallFrom,
    deepest_fall_to: equity.deepestFallTo,
    caption: equity.caption,
  };
}

export function strategyCardDocument(slug: string): unknown | undefined {
  const card: StrategyCardResponse | undefined = strategyCard(slug);
  if (card === undefined || !visibleSlugs().includes(slug)) return undefined;
  return {
    slug: card.slug,
    name: card.name,
    instrument: card.instrument,
    version: card.version,
    status: card.status,
    status_label: card.statusLabel,
    rules: card.rules.map((line: RuleLine) => ({ kind: line.kind, text: line.text })),
    replicates: { idea: card.replicates.idea, url: card.replicates.url },
    reference_line: card.referenceLine,
    worst_month_paise: n(card.worstMonthPaise),
    deepest_fall_paise: n(card.deepestFallPaise),
    return_paise: n(card.returnPaise),
    gate_status: card.gateStatus,
    robustness_lines: card.robustnessLines,
    curve: curve(card.curve),
    trades: card.trades,
    period: card.period,
    fees_paise: n(card.feesPaise),
    funding_paise: n(card.fundingPaise),
    slippage_paise: n(card.slippagePaise),
    notes: card.notes,
    stamp: card.stamp,
    past_results_line: card.pastResultsLine,
    can_switch_on: card.canSwitchOn,
    ...(card.paperNote === undefined ? {} : { paper_note: card.paperNote }),
    ...(card.switchOnReason === undefined ? {} : { switch_on_reason: card.switchOnReason }),
  };
}

export function switchOnDefaultsDocument(slug: string): unknown | undefined {
  const defaults: SwitchOnDefaults | undefined = switchOnDefaults(slug);
  if (defaults === undefined || !visibleSlugs().includes(slug)) return undefined;
  return {
    slug: defaults.slug,
    name: defaults.name,
    instrument: defaults.instrument,
    version: defaults.version,
    budget_paise: n(defaults.budgetPaise),
    max_budget_paise: n(defaults.maxBudgetPaise),
    per_trade_paise: n(defaults.perTradePaise),
    per_trade_cap_paise: n(defaults.perTradeCapPaise),
    daily_loss_paise: n(defaults.dailyLossPaise),
    daily_loss_cap_paise: n(defaults.dailyLossCapPaise),
    total_loss_paise: n(defaults.totalLossPaise),
    worst_day_paise: n(defaults.worstDayPaise),
    expiry_days: defaults.expiryDays,
    // `strategies.approval_fields()`, which the defaults route spreads in.
    automatic_unlocked: defaults.automaticUnlocked,
    automatic_note: defaults.automaticNote,
  };
}

/**
 * `POST /v1/strategies/{slug}/switch-on`, re-priced.
 *
 * The arithmetic is `lib/server/switch-on.ts`'s, which stands in for `k1.py`:
 * the form sends the **rupees he typed** and the server scales them, so no
 * browser multiplies a budget by a percentage. A refused limit comes back the
 * way the api refuses it - a `detail` and a status - not as a 200 with a flag.
 *
 * The api sends `automatic_unlocked` and `automatic_note` here too; they are left
 * out so the form's fallback to the defaults it was given stays covered.
 */
export function switchOnPreviewDocument(
  slug: string,
  input: SwitchOnInput,
): { status: number; body: unknown } {
  const result = switchOnPreview(slug, input);
  if (!result.ok) return { status: result.status, body: { detail: result.error } };
  const preview = result.preview;
  return {
    status: 200,
    body: {
      slug: preview.slug,
      instrument: preview.instrument,
      version: preview.version,
      budget_paise: n(preview.budgetPaise),
      per_trade_paise: n(preview.perTradePaise),
      per_trade_cap_paise: n(preview.perTradeCapPaise),
      daily_loss_paise: n(preview.dailyLossPaise),
      daily_loss_cap_paise: n(preview.dailyLossCapPaise),
      total_loss_paise: n(preview.totalLossPaise),
      worst_day_paise: n(preview.worstDayPaise),
      approval: preview.approval,
      expiry_days: preview.expiryDays,
      allowed: preview.allowed,
      ...(preview.blockReason === undefined ? {} : { block_reason: preview.blockReason }),
    },
  };
}
