/**
 * S20 and S21, from the api's JSON to the screens' types.
 *
 * `POST /v1/rules/readback` mirrors `rule_readback.v1`, so most of the work
 * here is the casing. Two fields are **not** in that schema and arrive because
 * `rules.readback` adds them after validating:
 *
 * - `supported_summary`, the vocabulary, for the "I can't do that yet" card.
 * - `refusal`, when a case has no stop. The api empties `cases` and sets
 *   `can_confirm` false in the same breath, so by the time it reaches a screen
 *   there is nothing to confirm by mistake.
 *
 * `GET /v1/rules/{id}` sends `whole: null` and no cases for a rule that has
 * never been backtested, which is why `decodeRuleBacktest` returns a nullable
 * block rather than inventing zeros.
 */

import type {
  BacktestRequested,
  CaseResult,
  MyRule,
  ReadbackCase,
  ReadbackLine,
  ReadbackResponse,
  RuleBacktestResponse,
  RuleChange,
  RuleVersion,
  RunSwitched,
  SavedReadback,
  SavedRule,
  Unsupported,
} from '../../wire/rules';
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
  optText,
  paise,
  raw,
  text,
  type WireObject,
  optRaw,
} from '../wire';

const GATE = ['not_run', 'passed', 'did_not_pass', 'stale'] as const;

const LINE_KINDS = ['when', 'then', 'stop', 'target', 'time_exit', 'signal_exit'] as const;

function line(row: WireObject, path: string): ReadbackLine {
  return {
    kind: oneOf(row.kind, `${path}.kind`, LINE_KINDS),
    text: text(row.text, `${path}.text`),
    amber: bool(row.amber, `${path}.amber`),
    valueRef: raw(row.value_ref, `${path}.value_ref`),
  };
}

function readbackCase(row: WireObject, path: string): ReadbackCase {
  return {
    caseId: raw(row.case_id, `${path}.case_id`),
    // The one string the model is allowed to write, and it still goes through
    // the scrub: a label is his words back, and his words could name a feed.
    label: text(row.label, `${path}.label`),
    lines: list(row.lines, `${path}.lines`, line),
    unsupportedParts: arrOr(row.unsupported_parts, `${path}.unsupported_parts`).map((part, i) =>
      text(part, `${path}.unsupported_parts[${i}]`),
    ),
  };
}

function unsupported(row: WireObject, path: string): Unsupported {
  const nearest = row.nearest;
  return {
    // `reason` is open on the wire (`{"type": "string"}`) and closed in
    // `fortitude_rules.vocabulary.Reason`. Read it as the string the api sent
    // so a new reason code shows its message rather than failing the screen.
    reason: raw(row.reason, `${path}.reason`) as Unsupported['reason'],
    message: text(row.message, `${path}.message`),
    quote: text(row.quote, `${path}.quote`),
    needsAck: bool(row.needs_ack, `${path}.needs_ack`),
    nearestLabel: nullableText(row.nearest_label, `${path}.nearest_label`),
    nearest:
      nearest === undefined || nearest === null
        ? null
        : readbackCase(obj(nearest, `${path}.nearest`), `${path}.nearest`),
  };
}

export function decodeReadback(value: unknown): ReadbackResponse {
  const body = obj(value, 'readback');
  const refusal = body.refusal;
  return {
    instrument: nullableText(body.instrument, 'readback.instrument'),
    question: nullableText(body.question, 'readback.question'),
    amberCount: intOr(body.amber_count, 'readback.amber_count', 0),
    canConfirm: bool(body.can_confirm, 'readback.can_confirm'),
    cases: list(body.cases, 'readback.cases', readbackCase),
    unsupported: list(body.unsupported, 'readback.unsupported', unsupported),
    notes: arrOr(body.notes, 'readback.notes').map((n, i) => text(n, `readback.notes[${i}]`)),
    footer: arrOr(body.footer, 'readback.footer').map((f, i) => text(f, `readback.footer[${i}]`)),
    supportedSummary: text(body.supported_summary, 'readback.supported_summary'),
    refusal:
      refusal === undefined || refusal === null
        ? undefined
        : (() => {
            const row = obj(refusal, 'readback.refusal');
            return {
              reason: raw(row.reason, 'readback.refusal.reason') as Unsupported['reason'],
              message: text(row.message, 'readback.refusal.message'),
            };
          })(),
  };
}

// ---------------------------------------------------------------------------
// The list above the composer, and what a save answers
// ---------------------------------------------------------------------------

function myRule(row: WireObject, path: string): MyRule {
  return {
    ruleId: raw(row.rule_id, `${path}.rule_id`),
    name: text(row.name, `${path}.name`),
    instrument: text(row.instrument, `${path}.instrument`),
    version: int(row.version, `${path}.version`),
    createdAt: raw(row.created_at, `${path}.created_at`),
    gateStatus: oneOf(row.gate_status, `${path}.gate_status`, GATE),
    running: bool(row.running, `${path}.running`),
    canRunOnPaper: bool(row.can_run_on_paper, `${path}.can_run_on_paper`),
    runBlockReason: optText(row.run_block_reason, `${path}.run_block_reason`),
    // Older api builds send none of these three: absent reads as unknown, and
    // the row leaves the words out rather than saying "0 cases".
    cases: row.cases === undefined || row.cases === null ? null : int(row.cases, `${path}.cases`),
    timeframe: nullableText(row.timeframe ?? null, `${path}.timeframe`),
    runStatus:
      row.run_status === undefined || row.run_status === null
        ? null
        : oneOf(row.run_status, `${path}.run_status`, RUN_STATUS),
  };
}

/** `supported_summary` on `GET /v1/rules`: the parser's own vocabulary sentence. */
export function decodeSupportedSummary(value: unknown): string | null {
  const body = obj(value, 'rules');
  return body.supported_summary === undefined || body.supported_summary === null
    ? null
    : text(body.supported_summary, 'rules.supported_summary');
}

export function decodeMyRules(value: unknown): MyRule[] {
  return list(obj(value, 'rules').rules, 'rules.rules', myRule);
}

/**
 * `POST /v1/rules` and `POST /v1/rules/{id}/versions`.
 *
 * An edit that changed nothing answers `no_change` with the version that is
 * already there, and no `name` or `instrument`, so those fall back to what the
 * screen already has rather than being invented here.
 */
export function decodeSavedRule(value: unknown): SavedRule {
  const body = obj(value, 'saved');
  return {
    ruleId: raw(body.rule_id, 'saved.rule_id'),
    version: int(body.version, 'saved.version'),
    name: optText(body.name, 'saved.name') ?? '',
    instrument: optText(body.instrument, 'saved.instrument') ?? '',
    noChange: boolOr(body.no_change, 'saved.no_change', false),
    changes: list(body.changes, 'saved.changes', change),
    message: text(body.message, 'saved.message'),
  };
}

// ---------------------------------------------------------------------------
// S21
// ---------------------------------------------------------------------------

function caseResult(row: WireObject, path: string): CaseResult {
  return {
    caseId: raw(row.case_id, `${path}.case_id`),
    label: text(row.label, `${path}.label`),
    worstMonthPaise: paise(row.worst_month_paise, `${path}.worst_month_paise`),
    deepestFallPaise: paise(row.deepest_fall_paise, `${path}.deepest_fall_paise`),
    returnPaise: paise(row.return_paise, `${path}.return_paise`),
    trades: int(row.trades, `${path}.trades`),
    winRate: text(row.win_rate, `${path}.win_rate`),
    averageHold: text(row.average_hold, `${path}.average_hold`),
    tooFewTrades: bool(row.too_few_trades, `${path}.too_few_trades`),
    skippedSignals: intOr(row.skipped_signals, `${path}.skipped_signals`, 0),
  };
}

function change(row: WireObject, path: string): RuleChange {
  return {
    kind: oneOf(row.kind, `${path}.kind`, ['added', 'removed', 'changed'] as const),
    where: text(row.where, `${path}.where`),
    before: nullableText(row.before, `${path}.before`),
    after: nullableText(row.after, `${path}.after`),
    text: text(row.text, `${path}.text`),
  };
}

function version(row: WireObject, path: string): RuleVersion {
  return {
    version: int(row.version, `${path}.version`),
    createdAt: raw(row.created_at, `${path}.created_at`),
    createdBy: oneOf(row.created_by, `${path}.created_by`, ['user', 'ai_readback'] as const),
    changes: list(row.changes, `${path}.changes`, change),
    gateStatus: oneOf(row.gate_status, `${path}.gate_status`, GATE),
    running: bool(row.running, `${path}.running`),
  };
}

export function decodeRuleBacktest(value: unknown): RuleBacktestResponse {
  const body = obj(value, 'rule');
  const whole = body.whole;
  return {
    ruleId: raw(body.rule_id, 'rule.rule_id'),
    name: text(body.name, 'rule.name'),
    instrument: text(body.instrument, 'rule.instrument'),
    version: int(body.version, 'rule.version'),
    whole:
      whole === undefined || whole === null
        ? null
        : caseResult(obj(whole, 'rule.whole'), 'rule.whole'),
    cases: list(body.cases, 'rule.cases', caseResult),
    gateStatus: oneOf(body.gate_status, 'rule.gate_status', GATE),
    robustnessLines: arrOr(body.robustness_lines, 'rule.robustness_lines').map((l, i) =>
      text(l, `rule.robustness_lines[${i}]`),
    ),
    period: optText(body.period, 'rule.period'),
    sourceTag: optText(body.source_tag, 'rule.source_tag'),
    neverTriggered: optText(body.never_triggered, 'rule.never_triggered'),
    canRunOnPaper: bool(body.can_run_on_paper, 'rule.can_run_on_paper'),
    runBlockReason: optText(body.run_block_reason, 'rule.run_block_reason'),
    versions: list(body.versions, 'rule.versions', version),
    // Older api builds send no `run_status`; absent reads as "not on", so the
    // screen offers neither Pause nor Resume rather than guessing.
    runStatus:
      body.run_status === undefined || body.run_status === null
        ? null
        : oneOf(body.run_status, 'rule.run_status', RUN_STATUS),
    readback:
      body.readback === undefined || body.readback === null
        ? null
        : savedReadback(obj(body.readback, 'rule.readback')),
  };
}

function savedReadback(row: WireObject): SavedReadback {
  const path = 'rule.readback';
  return {
    instrument: text(row.instrument, `${path}.instrument`),
    timeframe: text(row.timeframe, `${path}.timeframe`),
    cases: list(row.cases, `${path}.cases`, readbackCase),
    notes: arrOr(row.notes, `${path}.notes`).map((n, i) => text(n, `${path}.notes[${i}]`)),
    footer: arrOr(row.footer, `${path}.footer`).map((f, i) => text(f, `${path}.footer[${i}]`)),
  };
}

const RUN_STATUS = ['running', 'paused'] as const;

export function decodeBacktestRequested(value: unknown): BacktestRequested {
  const body = obj(value, 'backtest');
  return {
    ruleId: raw(body.rule_id, 'backtest.rule_id'),
    version: int(body.version, 'backtest.version'),
    queued: bool(body.queued, 'backtest.queued'),
    message: text(body.message, 'backtest.message'),
  };
}

export function decodeRunSwitched(value: unknown): RunSwitched {
  const body = obj(value, 'run');
  return {
    ruleId: optRaw(body.rule_id, 'run.rule_id'),
    runId: raw(body.run_id, 'run.run_id'),
    status: oneOf(body.status, 'run.status', [...RUN_STATUS, 'stopped'] as const),
    message: text(body.message, 'run.message'),
  };
}
