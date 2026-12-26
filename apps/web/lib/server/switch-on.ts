/**
 * The switch-on limits, worked out on the **server** (S19, M3).
 *
 * Everything under `lib/server/` runs only inside a route handler or a server
 * component. It is the one place in the web app allowed to do arithmetic on
 * rupees, because the real api will do it instead and this is standing in for
 * it. `apps/web/tests/server-only.test.ts` fails the build if a client
 * component imports from here.
 *
 * The rules it enforces are K1's ceilings and M3's steps: 2% of the budget on a
 * trade, 5% a day, 15% in total, a budget no larger than his free money, and
 * **the approval he picked** (D14), echoed back as asked.
 */

import { strategyCard, switchOnDefaults, visibleSlugs } from '../fixtures/marketplace';
import { decodeRuleBacktest } from '../api/decode/rules';
import { decodeSwitchOnDefaults } from '../api/decode/marketplace';
import { ruleDocument, ruleSwitchOnDocument } from './wire/rules';
import type { Approval, SwitchOnDefaults, SwitchOnPreview } from '../wire/marketplace';

/** K1 ceilings, as basis points of the budget. */
const PER_TRADE_BPS = 200n; // 2%
const DAILY_BPS = 500n; // 5%
const TOTAL_BPS = 1500n; // 15%

export interface SwitchOnInput {
  budgetRupees?: string | number;
  perTradeRupees?: string | number;
  dailyLossRupees?: string | number;
  approval?: Approval;
}

export type SwitchOnResult =
  { ok: true; preview: SwitchOnPreview } | { ok: false; status: 404 | 409; error: string };

/** Rupees as typed, to integer paise. Null for anything but whole rupees. */
function rupeesToPaise(value: unknown): bigint | null {
  if (typeof value !== 'string' && typeof value !== 'number') return null;
  const text = String(value).trim();
  if (!/^\d{1,9}$/.test(text)) return null;
  return BigInt(text) * 100n;
}

function share(paise: bigint, bps: bigint): bigint {
  return (paise * bps) / 10_000n;
}

/**
 * A marketplace strategy or one of his own rules: both reach S19, and both are
 * refused the same way when the gate did not pass (PRD test 9).
 */
function target(
  slug: string,
): { defaults: SwitchOnDefaults; allowed: boolean; reason?: string } | undefined {
  const card = strategyCard(slug);
  const defaults = switchOnDefaults(slug);
  if (card !== undefined && defaults !== undefined && visibleSlugs().includes(slug)) {
    return { defaults, allowed: card.canSwitchOn, reason: card.switchOnReason };
  }
  // His own rule, which now has its own route: `GET /v1/rules/{id}/switch-on`
  // answers the figures and `GET /v1/rules/{id}` the gate, so the stand-in
  // stands in for both rather than keeping a fixture of its own.
  const document = ruleDocument(slug);
  const ruleDefaults = ruleSwitchOnDocument(slug);
  if (document !== undefined && ruleDefaults !== undefined) {
    const rule = decodeRuleBacktest(document);
    return {
      defaults: decodeSwitchOnDefaults(ruleDefaults),
      allowed: rule.canRunOnPaper,
      reason: rule.runBlockReason,
    };
  }
  return undefined;
}

export function switchOnPreview(slug: string, input: SwitchOnInput): SwitchOnResult {
  // A slug the desk has not published is a plain not-found: what it is still
  // testing, or has retired, is not a trader's business.
  const found = target(slug);
  if (found === undefined) return { ok: false, status: 404, error: 'No such strategy.' };
  const { defaults } = found;
  if (!found.allowed) {
    return {
      ok: false,
      status: 409,
      error: found.reason ?? 'This strategy cannot be switched on.',
    };
  }

  const maxBudget = BigInt(defaults.maxBudgetPaise);
  const budget = rupeesToPaise(input.budgetRupees) ?? BigInt(defaults.budgetPaise);
  const perTradeCap = share(budget, PER_TRADE_BPS);
  const dailyCap = share(budget, DAILY_BPS);
  const total = share(budget, TOTAL_BPS);
  const perTrade = rupeesToPaise(input.perTradeRupees) ?? perTradeCap;
  const dailyLoss = rupeesToPaise(input.dailyLossRupees) ?? dailyCap;

  // He may tighten anything and loosen nothing (M3 step 3). The worst day is
  // the daily loss limit itself: that is what signing it means.
  let blockReason: string | undefined;
  if (budget === 0n) blockReason = 'Set a budget first.';
  else if (budget > maxBudget) blockReason = 'That budget is more than your free money.';
  else if (perTrade > perTradeCap) blockReason = 'Most you lose on a trade is 2% of the budget.';
  else if (dailyLoss > dailyCap) blockReason = 'The daily loss limit is at most 5% of the budget.';

  const approval: Approval = input.approval === 'automatic' ? 'automatic' : 'confirm_each';

  return {
    ok: true,
    preview: {
      slug: defaults.slug,
      instrument: defaults.instrument,
      version: defaults.version,
      budgetPaise: String(budget),
      perTradePaise: String(perTrade),
      perTradeCapPaise: String(perTradeCap),
      dailyLossPaise: String(dailyLoss),
      dailyLossCapPaise: String(dailyCap),
      totalLossPaise: String(total),
      worstDayPaise: String(dailyLoss),
      approval,
      automaticUnlocked: defaults.automaticUnlocked,
      automaticNote: defaults.automaticNote,
      expiryDays: defaults.expiryDays,
      allowed: blockReason === undefined,
      blockReason,
    },
  };
}
