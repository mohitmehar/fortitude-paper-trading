/**
 * Stand-in responses for S21, and **read-back documents used only by tests**.
 *
 * `GET /v1/rules/{rule_id}` is real, so `ruleDocument` stands in for it in the
 * api's shape: snake_case, integer paise, `win_rate` as counts rather than a
 * bare percentage (`rules._case` writes "19 of 34 trades made money"), and
 * `whole: null` with a `run_block_reason` for a rule that has never been
 * backtested.
 *
 * `POST /v1/rules/readback` is **deliberately not here**. It answers 503 - the
 * api holds no model key - and `lib/server/wire/index.ts` refuses it with the
 * api's own sentence. `READBACK_*` below are decoder test vectors, not an
 * endpoint: they exist so `tests/rules.test.tsx` can prove the boundary reads
 * `rule_readback.v1` correctly without a parser of our own. The web app had a
 * second implementation of spec 08's vocabulary in `lib/server/readback.ts`;
 * it is deleted, because two parsers is exactly the failure D7 is about.
 */
import { AUTOMATIC_NOTE } from '../../fixtures/marketplace';

const WHOLE = {
  case_id: 'whole',
  label: 'The whole rule',
  worst_month_paise: -168_000,
  deepest_fall_paise: 243_000,
  return_paise: 291_000,
  trades: 34,
  win_rate: '19 of 34 trades made money',
  average_hold: '4 days',
  too_few_trades: false,
  skipped_signals: 0,
};

const CASES = [
  {
    case_id: 'case-1',
    label: 'Buy gold on a 2% fall',
    worst_month_paise: -168_000,
    deepest_fall_paise: 243_000,
    return_paise: 318_000,
    trades: 27,
    win_rate: '16 of 27 trades made money',
    average_hold: '4 days',
    too_few_trades: false,
    skipped_signals: 2,
  },
  {
    case_id: 'case-2',
    label: 'Buy gold at a new 20-day high',
    worst_month_paise: -96_000,
    deepest_fall_paise: 131_000,
    // A case that lost money, shown plainly beside one that did not.
    return_paise: -27_000,
    trades: 7,
    win_rate: '3 of 7 trades made money',
    average_hold: '6 days',
    // Under 10 trades (spec 08): too few to judge, and the screen says so
    // rather than letting him read a win rate off 7 trades.
    too_few_trades: true,
    skipped_signals: 1,
  },
];

const VERSIONS = [
  {
    version: 2,
    created_at: '6 Nov 2026, 19:42',
    created_by: 'user',
    running: true,
    gate_status: 'passed',
    changes: [
      {
        kind: 'changed',
        where: 'Buy gold on a 2% fall / stop',
        before: 'Stop 1.5% below entry',
        after: 'Stop 2% below entry',
        text: 'Changed: Buy gold on a 2% fall / stop: Stop 1.5% below entry -> Stop 2% below entry',
      },
      {
        kind: 'added',
        where: "case 'Buy gold at a new 20-day high'",
        before: null,
        after: 'new case',
        text: "Added: case 'Buy gold at a new 20-day high': new case",
      },
    ],
  },
  {
    version: 1,
    created_at: '4 Nov 2026, 11:08',
    created_by: 'ai_readback',
    running: false,
    gate_status: 'passed',
    changes: [],
  },
];

/**
 * `readback` on `GET /v1/rules/{id}`: the saved version read back by
 * `fortitude_rules.readback.saved_readback`, in its words. Nothing is amber.
 */
const GOLD_DIP_READBACK = {
  instrument: 'Gold',
  timeframe: 'daily',
  cases: [
    {
      case_id: 'case-1',
      label: 'Buy gold on a 2% fall',
      lines: [
        {
          kind: 'when',
          text: 'When gold falls 2% or more over 24 hours',
          amber: false,
          value_ref: 'case-1.entry.0',
        },
        {
          kind: 'then',
          text: 'Then buy gold, risking ₹400 at the stop',
          amber: false,
          value_ref: 'case-1.risk',
        },
        { kind: 'stop', text: 'Stop 2% below entry', amber: false, value_ref: 'case-1.stop' },
        {
          kind: 'target',
          text: 'Take profit 3% above entry',
          amber: false,
          value_ref: 'case-1.target',
        },
        {
          kind: 'time_exit',
          text: 'Leave after 7 days',
          amber: false,
          value_ref: 'case-1.time_exit',
        },
      ],
      unsupported_parts: [],
    },
    {
      case_id: 'case-2',
      label: 'Buy gold at a new 20-day high',
      lines: [
        {
          kind: 'when',
          text: 'When gold closes above its 20-day high',
          amber: false,
          value_ref: 'case-2.entry.0',
        },
        {
          kind: 'then',
          text: 'Then buy gold, risking ₹400 at the stop',
          amber: false,
          value_ref: 'case-2.risk',
        },
        { kind: 'stop', text: 'Stop 2% below entry', amber: false, value_ref: 'case-2.stop' },
      ],
      unsupported_parts: [],
    },
  ],
  notes: [],
  footer: ['Decides on closed daily prices; trades fill at the next open.'],
};

const RULES: Record<string, unknown> = {
  'gold-dip': {
    rule_id: 'gold-dip',
    name: 'Buy gold on 2% falls',
    instrument: 'Gold',
    version: 2,
    whole: WHOLE,
    cases: CASES,
    gate_status: 'passed',
    robustness_lines: [
      '1 in 7 reshuffles of the trade order ran into the 15% loss limit',
      '1 in 6 resamples of the trades ended in a loss',
    ],
    period: '2023-11-04 to 2026-11-04',
    source_tag: 'Daily closes from exchange price history',
    can_run_on_paper: true,
    versions: VERSIONS,
    run_status: 'running',
    readback: GOLD_DIP_READBACK,
  },
  'silver-rsi': {
    rule_id: 'silver-rsi',
    name: 'Silver when RSI is low',
    instrument: 'Silver',
    version: 1,
    whole: { ...WHOLE, trades: 19, win_rate: '9 of 19 trades made money' },
    cases: [{ ...CASES[0], case_id: 'case-1', label: 'Buy silver when RSI(14) is below 30' }],
    gate_status: 'did_not_pass',
    robustness_lines: [],
    period: '2023-11-04 to 2026-11-04',
    source_tag: 'Daily closes from exchange price history',
    can_run_on_paper: false,
    run_block_reason: 'Did not pass. Not enough trades (19 of 30)',
    versions: [{ ...VERSIONS[1], gate_status: 'did_not_pass' }],
  },
  // Never backtested: the api sends no figures at all rather than zeros.
  'oil-20-day-high': {
    rule_id: 'oil-20-day-high',
    name: 'Oil on a 20-day high',
    instrument: 'Oil',
    version: 1,
    whole: null,
    cases: [],
    gate_status: 'not_run',
    robustness_lines: [],
    can_run_on_paper: false,
    run_block_reason: 'Run the backtest and safety check first.',
    versions: [{ ...VERSIONS[1], gate_status: 'not_run' }],
  },
  // Passed and not on: the one the slide can switch on in the browser suite.
  'gold-high': {
    rule_id: 'gold-high',
    name: 'Gold at a 20-day high',
    instrument: 'Gold',
    version: 1,
    whole: { ...WHOLE, trades: 31, win_rate: '17 of 31 trades made money' },
    cases: [{ ...CASES[0], case_id: 'case-1', label: 'Buy gold at a new 20-day high' }],
    gate_status: 'passed',
    robustness_lines: ['1 in 9 reshuffles of the trade order ran into the 15% loss limit'],
    period: '2023-11-04 to 2026-11-04',
    source_tag: 'Daily closes from exchange price history',
    can_run_on_paper: true,
    versions: [{ ...VERSIONS[1] }],
    run_status: null,
  },
};

export function ruleDocument(ruleId: string): unknown | undefined {
  return RULES[ruleId];
}

export function ruleIds(): string[] {
  return Object.keys(RULES);
}

/**
 * `GET /v1/rules` - the list above the composer (S20).
 *
 * Built from the same three documents `ruleDocument` serves, so the list and
 * the rule it links to cannot disagree. Every field here is one
 * `rules.list_rules` sends; the gate and the block sentence come from the
 * rule's own document rather than being written twice.
 */
export function myRulesDocument(): unknown {
  return {
    // `fortitude_rules.vocabulary.SUPPORTED_SUMMARY`, as `rules.list_rules` sends it.
    supported_summary:
      'Rules can use a price change over hours or days, a moving average (SMA or EMA), RSI, a ' +
      "new N-day high or low, a price level, a time of day, days of the week, or the US market's " +
      'open, close or hours, with up to 3 conditions to enter and 3 to exit.',
    rules: ruleIds().map((id, i) => {
      const rule = RULES[id] as Record<string, unknown>;
      return {
        rule_id: id,
        name: rule.name,
        instrument: rule.instrument,
        version: rule.version,
        // IST, as `created_at.isoformat()` sends it.
        created_at:
          ['2026-11-04T11:08:00+05:30', '2026-11-05T09:20:00+05:30', '2026-11-06T19:42:00+05:30'][
            i
          ] ?? '2026-11-07T08:15:00+05:30',
        gate_status: rule.gate_status,
        running: (rule.versions as { running: boolean }[])[0]?.running ?? false,
        // `rules.list_rules`: a rule already on cannot be switched on again.
        can_run_on_paper:
          rule.can_run_on_paper === true &&
          rule.run_status !== 'running' &&
          rule.run_status !== 'paused',
        ...(rule.run_block_reason === undefined ? {} : { run_block_reason: rule.run_block_reason }),
        cases: (rule.cases as unknown[]).length || null,
        timeframe: (rule.cases as unknown[]).length ? 'daily' : null,
        run_status: rule.run_status ?? null,
      };
    }),
  };
}

/**
 * `GET /v1/rules/{rule_id}/switch-on` - the same step S19 opens (spec 08, P3).
 *
 * The api's shape, with `rule_id` where a strategy has `slug`, and the K1
 * figures the real route works out from his paper account.
 */
export function ruleSwitchOnDocument(ruleId: string): unknown | undefined {
  const rule = RULES[ruleId] as Record<string, unknown> | undefined;
  if (rule === undefined) return undefined;
  return {
    rule_id: ruleId,
    name: rule.name,
    instrument: rule.instrument,
    version: rule.version,
    budget_paise: 1_000_000,
    max_budget_paise: 2_500_000,
    per_trade_paise: 20_000,
    per_trade_cap_paise: 20_000,
    daily_loss_paise: 50_000,
    daily_loss_cap_paise: 50_000,
    total_loss_paise: 150_000,
    worst_day_paise: 50_000,
    expiry_days: 30,
    automatic_unlocked: true,
    automatic_note: AUTOMATIC_NOTE,
  };
}

// ---------------------------------------------------------------------------
// Decoder test vectors for `rule_readback.v1`. Not served.
// ---------------------------------------------------------------------------

/**
 * The spec example: one case, two values he did not state, and Q25's hole.
 *
 * **`value_ref` is `<case_id>.<field>`**, exactly as
 * `fortitude_rules.readback._case_lines` writes it, because that is what a
 * confirm sends back: `amberChoice` splits it on the first dot and the server
 * reads the halves straight into `editing.set_value`. A vector with a
 * made-up ref would prove the split works against a shape the api never sends.
 */
export const READBACK_WITH_AMBER: unknown = {
  instrument: 'Gold',
  question: null,
  amber_count: 2,
  can_confirm: false,
  cases: [
    {
      case_id: 'case-1',
      label: 'Buy gold on a 2% fall',
      unsupported_parts: [],
      lines: [
        {
          kind: 'when',
          text: 'Gold falls 2% or more in a day',
          amber: false,
          value_ref: 'case-1.entry.0',
        },
        { kind: 'then', text: 'Buy gold', amber: false, value_ref: 'case-1.risk' },
        {
          kind: 'stop',
          text: "Stop 1.8% below entry - you didn't say; Fortitude suggests one day's typical move",
          amber: true,
          value_ref: 'case-1.stop',
        },
        { kind: 'target', text: 'Target 3% above entry', amber: false, value_ref: 'case-1.target' },
        {
          kind: 'time_exit',
          text: 'Close after 7 days',
          amber: false,
          value_ref: 'case-1.time_exit',
        },
      ],
    },
  ],
  unsupported: [
    {
      reason: 'TIME_OR_SESSION_NOT_YET',
      message: "I can't limit a rule to days, hours or the US market's open and close yet.",
      quote: 'but only on Mondays',
      needs_ack: true,
      nearest_label: 'Buy gold when it falls 2% in a day, any day',
      nearest: null,
    },
  ],
  notes: ['RSI is a number from 0 to 100 that says how hard a price has been pushed lately.'],
  footer: ['This rule says nothing about what to do if the market is shut.'],
  supported_summary:
    'Rules can use a price change over whole days, a moving average (SMA or EMA), RSI, a new N-day high or low, or a price level, with up to 3 conditions to enter and 3 to exit.',
};

/**
 * A rule with no stop. `rules.readback` empties the cases, sets `can_confirm`
 * false and adds `refusal`, so the screen has nothing it could confirm.
 */
export const READBACK_REFUSED: unknown = {
  instrument: 'Gold',
  question: null,
  amber_count: 0,
  can_confirm: false,
  cases: [],
  unsupported: [
    {
      reason: 'NO_STOP_POSSIBLE',
      message: 'Every rule needs a stop, so this one cannot be made runnable.',
      quote: 'hold forever, no stop',
      needs_ack: true,
      nearest_label: null,
      nearest: null,
    },
  ],
  notes: [],
  footer: [],
  refusal: {
    reason: 'NO_STOP_POSSIBLE',
    message: 'Every rule needs a stop, so this one cannot be made runnable.',
  },
  supported_summary: 'Rules can use a price change over whole days, a moving average (SMA or EMA).',
};
