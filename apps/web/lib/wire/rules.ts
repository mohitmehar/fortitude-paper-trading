/**
 * The wire shapes S20 and S21 read (Module 8: plain-words rules).
 *
 * The read-back mirrors `packages/rules-py/fortitude_rules/schemas/
 * rule_readback.v1.json`, in camelCase. Two properties of that schema matter
 * more than its fields:
 *
 * 1. **Code renders every line.** The only model-written string on a card is a
 *    case's one-line label. Values the model or a default supplied carry
 *    `amber: true` and are confirmed by a tap (rule 4).
 * 2. **A rule without a stop can never be made runnable.** `canConfirm` is the
 *    server's answer, and the reason arrives as an `unsupported` entry with
 *    `NO_STOP_POSSIBLE`. The screen has no path that works around it.
 *
 * Q25: time-of-day, weekday and US-session conditions are **not in
 * `rules_spec.v1`** and the backtester reads daily bars, so anything with a
 * clock or a session in it comes back as `TIME_OR_SESSION_NOT_YET` with the
 * nearest rule we can express. Nothing silently mis-parses.
 */

import type { Paise } from '../contracts';

export type ReadbackLineKind = 'when' | 'then' | 'stop' | 'target' | 'time_exit' | 'signal_exit';

/** The reason codes `fortitude_rules.vocabulary.Reason` can return. */
export type ReadbackReason =
  | 'INDICATOR_NOT_SUPPORTED'
  | 'TOO_MANY_CONDITIONS'
  | 'WINDOW_TOO_SHORT'
  | 'NEWS_OR_VIEW'
  | 'INSTRUMENT_NOT_AVAILABLE'
  | 'NEEDS_FUTURE_OR_OUTSIDE_DATA'
  | 'TIP_REQUEST'
  | 'NO_STOP_POSSIBLE'
  | 'TIME_OR_SESSION_NOT_YET'
  | 'TOO_MANY_CASES'
  | 'ONE_INSTRUMENT_ONLY'
  | 'VALUE_OUT_OF_RANGE'
  | 'OFF_TOPIC'
  | 'LINK_OR_IMAGE'
  | 'TRAILING_STOP_NOT_YET'
  | 'LEVERAGE_NOT_A_RULE';

export interface ReadbackLine {
  kind: ReadbackLineKind;
  /** Rendered by code from the validated spec. Plain words, no jargon. */
  text: string;
  /** True for a value he did not state. Amber until he taps it. */
  amber: boolean;
  /** Which field this is, so a tap can change the right one. */
  valueRef: string;
}

export interface ReadbackCase {
  caseId: string;
  /** The one line the model is allowed to write. */
  label: string;
  lines: ReadbackLine[];
  unsupportedParts: string[];
}

/** One part of his message that cannot become a rule, and the nearest that can. */
export interface Unsupported {
  reason: ReadbackReason;
  /** The fixed sentence for the reason. Written by code, not the model. */
  message: string;
  /** His own words, quoted back, so he can see what was not used. */
  quote: string;
  needsAck: boolean;
  /** "Buy gold when it falls 2% in a day" — null when there is no near rule. */
  nearestLabel: string | null;
  /** The nearest rule, read back the same way, or null. */
  nearest: ReadbackCase | null;
}

export interface ReadbackResponse {
  /** One instrument per strategy. Null when he has not named one. */
  instrument: string | null;
  /** At most one clarifying question a turn, and only when nothing defaults. */
  question: string | null;
  amberCount: number;
  /**
   * The server's answer to "may this be confirmed". False while an amber value
   * is unconfirmed, and false for good when a case has no stop.
   */
  canConfirm: boolean;
  cases: ReadbackCase[];
  unsupported: Unsupported[];
  /** "RSI is a number from 0 to 100…" — an explainer shown once (T7). */
  notes: string[];
  /** What the rule does not cover. */
  footer: string[];
  /** Everything the vocabulary can express, for the "I can't do that yet" card. */
  supportedSummary: string;
  /**
   * The refusal that cannot be worked around.
   *
   * `rules.readback` empties `cases`, sets `can_confirm` false and adds this
   * when any case has no stop, so the screen has nothing it could confirm by
   * mistake. `rule_readback.v1` does not carry it: the api adds it after
   * validating, which is why it is optional here.
   */
  refusal?: { reason: ReadbackReason; message: string };
}

export type GateStatus = 'not_run' | 'passed' | 'did_not_pass' | 'stale';

/**
 * One amber value he settled on the card, on its way back up.
 *
 * `caseId` and `field` are the two halves of a line's `valueRef`, which the
 * server reads straight into `fortitude_rules.editing.set_value`. `value`
 * absent means "that figure is right"; a figure means he changed it.
 */
export interface AmberChoice {
  caseId: string;
  field: string;
  value?: string;
}

/** A rule he has already written, for the list above the composer (S20). */
export interface MyRule {
  ruleId: string;
  name: string;
  instrument: string;
  version: number;
  /** When the rule was first confirmed, as the server sent it. */
  createdAt: string;
  gateStatus: GateStatus;
  /** True while a paper run is on this rule, running or paused. */
  running: boolean;
  canRunOnPaper: boolean;
  /** One plain sentence when it cannot run yet. */
  runBlockReason?: string;
  /** How many cases the newest version has; null when the server could not count them. */
  cases: number | null;
  /** "daily", "hourly" or "15-minute": the bars the rule decides on. Null when unknown. */
  timeframe: string | null;
  /** Running or paused when a paper run is on; null when not on. */
  runStatus: RunStatus | null;
}

/** What `POST /v1/rules` and `POST /v1/rules/{id}/versions` answer. */
export interface SavedRule {
  ruleId: string;
  version: number;
  name: string;
  instrument: string;
  /** True when the edit changed nothing, so no version was made. */
  noChange: boolean;
  changes: RuleChange[];
  message: string;
}

// ---------------------------------------------------------------------------
// S21: results by case, the gate, and versions
// ---------------------------------------------------------------------------

export interface CaseResult {
  caseId: string;
  label: string;
  worstMonthPaise: Paise;
  deepestFallPaise: Paise;
  returnPaise: Paise;
  trades: number;
  /**
   * Pre-formatted by the server, in counts rather than a bare percentage:
   * "5 of 9 trades made money", or "No trades".
   */
  winRate: string;
  /** "4 days". */
  averageHold: string;
  /** Under 10 trades: "Too few trades to judge" (spec 08). */
  tooFewTrades: boolean;
  /** Signals this case lost to another case holding a position. */
  skippedSignals: number;
}

export type RuleChangeKind = 'added' | 'removed' | 'changed';

export interface RuleChange {
  kind: RuleChangeKind;
  where: string;
  before: string | null;
  after: string | null;
  /** The sentence, worded by code exactly as the card words the rule. */
  text: string;
}

export interface RuleVersion {
  version: number;
  /** IST, as the server formatted it. */
  createdAt: string;
  createdBy: 'user' | 'ai_readback';
  changes: RuleChange[];
  gateStatus: 'not_run' | 'passed' | 'did_not_pass' | 'stale';
  /** The version a paper run is on right now. */
  running: boolean;
}

export interface RuleBacktestResponse {
  ruleId: string;
  name: string;
  instrument: string;
  version: number;
  /**
   * Whole-strategy figures first, then one block per case.
   *
   * **Null until the backtest has run.** `rules.get_rule` sends
   * `whole: null`, no cases and `run_block_reason` for a rule that has never
   * been tested, so the screen shows that rather than a row of zeros.
   */
  whole: CaseResult | null;
  cases: CaseResult[];
  gateStatus: 'not_run' | 'passed' | 'did_not_pass' | 'stale';
  robustnessLines: string[];
  /** Absent until the backtest has run. */
  period?: string;
  /** "Daily closes from exchange price history" — labelled by source. */
  sourceTag?: string;
  /** Shown instead of the figures when the rule never fired. */
  neverTriggered?: string;
  canRunOnPaper: boolean;
  /** One plain sentence when it cannot run. */
  runBlockReason?: string;
  versions: RuleVersion[];
  /**
   * Whether this rule's run is taking new entries (`running`), paused by him
   * (`paused`), or not on at all (null). A version's `running` is true for
   * both of the first two, because a paused run still owns its market.
   */
  runStatus: RunStatus | null;
  /**
   * The newest version read back as cards (design: "How I read it"), rendered
   * by the api in code from the stored spec. Null when it cannot be read back;
   * the section is then left out.
   */
  readback: SavedReadback | null;
}

/** A saved version, read back. Nothing is amber: every value was confirmed. */
export interface SavedReadback {
  instrument: string;
  /** "daily", "hourly" or "15-minute", picked by code. */
  timeframe: string;
  cases: ReadbackCase[];
  notes: string[];
  footer: string[];
}

export type RunStatus = 'running' | 'paused';

/** `POST /v1/rules/{id}/backtest`: queued, or already asked for today. */
export interface BacktestRequested {
  ruleId: string;
  version: number;
  queued: boolean;
  message: string;
}

/** `POST /v1/runs/{id}/pause`, `/resume` and `/switch-off`, and a rule's own pause and resume. */
export interface RunSwitched {
  /** Set only by the rule endpoints. */
  ruleId?: string;
  runId: string;
  status: RunStatus | 'stopped';
  message: string;
}
