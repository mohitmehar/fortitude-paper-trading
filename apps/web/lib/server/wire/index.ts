/**
 * The stand-in api: one table from a `/v1/...` path to the document it answers.
 *
 * `app/api/v1/[...path]/route.ts` is the only caller. Together they mean the
 * screens always fetch over HTTP and always decode the same shape, with or
 * without a database behind them, so `pnpm e2e` exercises the real path and
 * pointing `FORTITUDE_API_ORIGIN` at the api is the whole switch.
 *
 * Routes that are **missing from the api** are missing here too, and the ones
 * that refuse by design refuse here with the same status and the api's own
 * sentence - a stand-in that answered where the api does not would hide the
 * only thing worth knowing.
 */

import {
  accessLogDocument,
  alertDocument,
  alertsDocument,
  exportDocument,
  limitsDocument,
  meSettingsDocument,
  paperAccountDocument,
  tradingStatusDocument,
  whyDocument,
} from './trust';
import { myRulesDocument, ruleDocument, ruleSwitchOnDocument } from './rules';
import {
  marketplaceDocument,
  strategyCardDocument,
  switchOnDefaultsDocument,
  switchOnPreviewDocument,
} from './marketplace';
import type { SwitchOnInput } from '../switch-on';
import {
  accessRequestsDocument,
  adminHealthDocument,
  adminUsersDocument,
  aiCostDocument,
  killStatusDocument,
} from './admin';

export interface StandInResult {
  status: number;
  body: unknown;
}

function ok(body: unknown): StandInResult {
  return { status: 200, body };
}

function notFound(): StandInResult {
  return { status: 404, body: { detail: 'Not found. Check the details and try again.' } };
}

/**
 * The api's own refusal, with its own status and sentence.
 *
 * `fortitude_api.rules_port.UnavailableRules` raises 503 with
 * `copy.RULES_UNAVAILABLE` because reading a plain-words rule is a model call
 * and the api holds no model key. The composer has to show that, not a
 * read-back it made up, so the stand-in refuses identically.
 */
function unavailable(detail: string): StandInResult {
  return { status: 503, body: { detail } };
}

const RULES_UNAVAILABLE = 'Rule writing is not available right now. Try again shortly.';

// `fortitude_api.copy`, verbatim: the stand-in says what the api says.
const SWITCH_ON_DONE = 'Switched on. Each trade it suggests waits for you to confirm.';
const RULES_BACKTEST_QUEUED = 'Testing it now. The results land on this screen.';
const RULES_PAUSED = 'Paused. No new entries. Any stop you already have stays in place.';
const RULES_RESUMED = 'Running again. Each trade it suggests waits for you to confirm.';
const RULES_NOT_RUNNING = 'That rule is not running.';
const RULES_ALREADY_RUNNING = 'That rule is already running.';

function conflict(detail: string): StandInResult {
  return { status: 409, body: { detail } };
}

/**
 * Pause, resume and backtest for one of his rules, as `rules._switch_run` and
 * `rules.request_backtest` answer them.
 *
 * Stateless on purpose: a rule whose document says `run_status: 'running'`
 * can be paused and not resumed, and one that is not on can be neither. A
 * stand-in that remembered would be a second store to keep honest.
 */
function ruleAction(ruleId: string, action: string, body: unknown): StandInResult | undefined {
  const rule = ruleDocument(ruleId) as Record<string, unknown> | undefined;
  if (rule === undefined) return notFound();
  const status = rule.run_status;
  const runId = `run-${ruleId}`;
  switch (action) {
    case 'backtest': {
      const asked =
        typeof body === 'object' && body !== null ? (body as { version?: unknown }).version : null;
      return ok({
        rule_id: ruleId,
        version: typeof asked === 'number' ? asked : rule.version,
        queued: true,
        message: RULES_BACKTEST_QUEUED,
      });
    }
    case 'pause':
      return status === 'running'
        ? ok({ rule_id: ruleId, run_id: runId, status: 'paused', message: RULES_PAUSED })
        : conflict(RULES_NOT_RUNNING);
    case 'resume':
      return status === 'paused'
        ? ok({ rule_id: ruleId, run_id: runId, status: 'running', message: RULES_RESUMED })
        : conflict(status === 'running' ? RULES_ALREADY_RUNNING : RULES_NOT_RUNNING);
    case 'versions':
      // An edit is a re-read of his words, and nothing can read one here.
      return unavailable(RULES_UNAVAILABLE);
    default:
      return undefined;
  }
}

/**
 * The switch-on body, read without trusting it.
 *
 * The limits travel as the **rupees he typed** and the server scales them, so
 * every field here is a string or a number and nothing is multiplied until it
 * reaches `lib/server/switch-on.ts`.
 */
function switchOnInput(body: unknown): SwitchOnInput {
  if (typeof body !== 'object' || body === null) return {};
  const row = body as Record<string, unknown>;
  const rupees = (value: unknown): string | number | undefined =>
    typeof value === 'string' || typeof value === 'number' ? value : undefined;
  return {
    budgetRupees: rupees(row.budgetRupees ?? row.budget_rupees),
    perTradeRupees: rupees(row.perTradeRupees ?? row.per_trade_rupees),
    dailyLossRupees: rupees(row.dailyLossRupees ?? row.daily_loss_rupees),
    approval: row.approval === 'automatic' ? 'automatic' : 'confirm_each',
  };
}

function intParam(query: URLSearchParams, name: string, fallback: number): number {
  const raw = query.get(name);
  if (raw === null) return fallback;
  const value = Number.parseInt(raw, 10);
  return Number.isSafeInteger(value) && value > 0 ? value : fallback;
}

/**
 * `method` is upper case; `path` starts with `/v1/`; `body` is the parsed JSON
 * of a POST, or undefined.
 */
export function standIn(
  method: string,
  path: string,
  query: URLSearchParams,
  body?: unknown,
): StandInResult | undefined {
  if (method === 'GET') {
    switch (path) {
      case '/v1/limits':
        return ok(limitsDocument());
      case '/v1/alerts':
        return ok(alertsDocument(intParam(query, 'limit', 50)));
      case '/v1/trading-status':
        return ok(tradingStatusDocument());
      case '/v1/me/settings':
        return ok(meSettingsDocument());
      case '/v1/me/access-log':
        return ok(accessLogDocument());
      case '/v1/paper-account':
        return ok(paperAccountDocument());
      case '/v1/export':
        return ok(exportDocument());
      case '/v1/strategies':
        return ok(marketplaceDocument());
      case '/v1/rules':
        return ok(myRulesDocument());
      case '/v1/admin/health':
        return ok(adminHealthDocument());
      case '/v1/admin/access-requests':
        return ok(accessRequestsDocument());
      case '/v1/admin/users':
        return ok(adminUsersDocument());
      case '/v1/admin/kill':
        return ok(killStatusDocument());
      case '/v1/admin/ai-cost':
        return ok(aiCostDocument());
      default:
        break;
    }
    const alert = /^\/v1\/alerts\/([^/]+)$/.exec(path);
    if (alert) {
      const found = alertDocument(decodeURIComponent(alert[1]));
      return found === undefined ? notFound() : ok(found);
    }
    const why = /^\/v1\/orders\/([^/]+)\/why$/.exec(path);
    if (why) {
      const found = whyDocument(decodeURIComponent(why[1]));
      return found === undefined ? notFound() : ok(found);
    }
    const ruleSwitchOn = /^\/v1\/rules\/([^/]+)\/switch-on$/.exec(path);
    if (ruleSwitchOn) {
      const found = ruleSwitchOnDocument(decodeURIComponent(ruleSwitchOn[1]));
      return found === undefined ? notFound() : ok(found);
    }
    const rule = /^\/v1\/rules\/([^/]+)$/.exec(path);
    if (rule) {
      const found = ruleDocument(decodeURIComponent(rule[1]));
      return found === undefined ? notFound() : ok(found);
    }
    const switchOn = /^\/v1\/strategies\/([^/]+)\/switch-on$/.exec(path);
    if (switchOn) {
      const found = switchOnDefaultsDocument(decodeURIComponent(switchOn[1]));
      return found === undefined ? notFound() : ok(found);
    }
    const strategy = /^\/v1\/strategies\/([^/]+)$/.exec(path);
    if (strategy) {
      const found = strategyCardDocument(decodeURIComponent(strategy[1]));
      return found === undefined ? notFound() : ok(found);
    }
  }

  if (method === 'POST') {
    if (path === '/v1/rules/readback') return unavailable(RULES_UNAVAILABLE);
    // Saving a rule is the confirm of a read-back, and nothing can read one
    // back here, so it refuses with the api's own sentence rather than
    // inventing a version he never saw.
    if (path === '/v1/rules') return unavailable(RULES_UNAVAILABLE);
    const ruleSwitchOn = /^\/v1\/rules\/([^/]+)\/switch-on$/.exec(path);
    if (ruleSwitchOn) {
      const ruleId = decodeURIComponent(ruleSwitchOn[1]);
      const priced = switchOnPreviewDocument(ruleId, switchOnInput(body));
      const confirming =
        typeof body === 'object' &&
        body !== null &&
        (body as { confirm?: unknown }).confirm === true;
      if (!confirming || priced.status !== 200) return priced;
      // The slide: the api answers 409 with the preview's own sentence when
      // anything blocks, and the preview plus a run when nothing does.
      const preview = priced.body as Record<string, unknown>;
      if (preview.allowed !== true) {
        return conflict(String(preview.block_reason ?? 'This rule cannot be switched on.'));
      }
      return ok({ ...preview, run_id: `run-${ruleId}`, message: SWITCH_ON_DONE });
    }
    const ruleAct = /^\/v1\/rules\/([^/]+)\/(backtest|pause|resume|versions)$/.exec(path);
    if (ruleAct) return ruleAction(decodeURIComponent(ruleAct[1]), ruleAct[2], body);
    const switchOn = /^\/v1\/strategies\/([^/]+)\/switch-on$/.exec(path);
    if (switchOn) {
      // The slide. Invented data can price a form but must never claim a run
      // was started, so the stand-in refuses the signature in so many words.
      if (typeof body === 'object' && body !== null && (body as { confirm?: unknown }).confirm) {
        return unavailable('This is a demo build: nothing can be switched on here.');
      }
      return switchOnPreviewDocument(decodeURIComponent(switchOn[1]), switchOnInput(body));
    }
  }

  return undefined;
}
