/**
 * Stand-in responses for S27–S32, **in the api's own shape**.
 *
 * These replace `lib/fixtures/trust.ts`, which held the same figures in the
 * screens' camelCase. Holding them the other way round is the point: the pages
 * fetch, the one decoder in `lib/api/decode/trust.ts` narrows, and there is no
 * second shape for a screen to be accidentally written against. Set
 * `FORTITUDE_API_ORIGIN` and the same decoder reads Postgres instead.
 *
 * So: snake_case keys, rupees as integer paise **numbers**, times already in
 * IST, and sentences the api owns quoted verbatim from `fortitude_api.copy`
 * (`EXPORT_TAX_NOTE`, `LIMITS_TIGHTEN_ONLY`, `TRADING_PAUSED*`, the guard
 * names) rather than paraphrased - that module has a scan over them.
 *
 * `lib/server/` is the one place in the web app allowed to work in rupees,
 * because it stands in for the api; `tests/screen-guards.test.ts` fails the
 * build if a client component imports from here.
 */

export const QUIET_HOURS = { start: '23:00', end: '07:00' } as const;

// ---------------------------------------------------------------------------
// S27: GET /v1/limits
// ---------------------------------------------------------------------------

export function limitsDocument(): unknown {
  return {
    // One run reached its daily loss limit. Open positions keep their stops;
    // only new entries stop (K1).
    paused_banner: {
      reason: 'Your gold strategy reached its daily loss limit, so it has stopped opening trades.',
      until: 'tomorrow at 5:30 in the morning',
    },
    // The real api's seven K1 limits, with ids (fortitude_api.limits).
    account_limits: [
      {
        id: 'per_trade',
        label: 'Most you can lose on one trade',
        paise: 50_000,
        note: '2% of your account. The standard limit.',
        tightenable: true,
        tighten_min: 10_000,
      },
      {
        id: 'day',
        label: 'Most you can lose in a day, on your own trades',
        paise: 125_000,
        note: '5% of your account. The standard limit.',
        tightenable: true,
        tighten_min: 50_000,
      },
      {
        id: 'account_day',
        label: 'Most the whole account can lose in a day',
        paise: 200_000,
        note: '8% of your account, counting strategies and the agent too.',
        tightenable: false,
      },
      {
        id: 'total',
        label: 'Most you can lose in total',
        paise: 375_000,
        note: '15% of your account.',
        tightenable: false,
      },
      {
        id: 'leverage',
        label: 'Highest leverage',
        value: '5x',
        note: 'Set on every order.',
        tightenable: false,
      },
      {
        id: 'open',
        label: 'Open positions at once',
        value: '3',
        note: 'The standard limit.',
        tightenable: true,
        tighten_min: 1,
      },
      {
        id: 'trades',
        label: 'Trades in a day',
        value: '5',
        note: 'The standard limit.',
        tightenable: true,
        tighten_min: 1,
      },
    ],
    today: {
      loss_paise: 25_000,
      account_loss_paise: 25_000,
      total_loss_paise: 0,
      open_positions: 3,
      entries_today: 2,
      resets_at: '2026-11-18T00:00:00+00:00',
    },
    guards: [
      {
        id: 'stopouts',
        name: 'Stop-outs in a day',
        description:
          'After 2 stop-outs in a day, new entries wait until the next day. That includes your own taps.',
        state: 'armed',
      },
      {
        id: 'cooldown',
        name: 'Cool-off after a stop',
        description:
          'After a stop-out you wait before the same instrument can open again. Closing a position is always allowed.',
        state: 'active',
        active_note: 'Silver: waiting until 16:41.',
      },
    ],
    runs: [
      {
        id: 'run-gold-trend',
        name: 'Gold trend-follower',
        kind: 'strategy',
        instrument: 'Gold',
        approval: 'confirm_each',
        confirmed_trades: 2,
        confirmed_trades_needed: 5,
        clean_days: 3,
        clean_days_needed: 7,
        automatic_available: true,
        mode_label: 'Asks you each time',
        check_line: 'Last checked 18 Nov, 05:31 IST. It looks each time a daily candle closes.',
        ends_at: '2026-12-10T10:00:00+00:00',
        last_signal: {
          at: '2026-11-16T00:00:00+00:00',
          line: 'Buy signal. You did not answer in time, so no trade was made.',
        },
        paused: {
          reason: 'It reached its daily loss limit.',
          until: 'tomorrow at 5:30 in the morning',
        },
        missed_cards: 2,
      },
      {
        id: 'run-gold-dip',
        name: 'Buy gold on 2% falls',
        kind: 'rules',
        instrument: 'Gold',
        approval: 'automatic',
        confirmed_trades: 5,
        confirmed_trades_needed: 5,
        clean_days: 7,
        clean_days_needed: 7,
        automatic_available: true,
        mode_label: 'Places trades for you',
        check_line: 'Last checked 18 Nov, 05:31 IST. It looks each time a daily candle closes.',
        ends_at: '2026-12-12T10:00:00+00:00',
        last_signal: { at: '2026-11-17T00:00:00+00:00', line: 'Buy signal. The trade was placed.' },
        missed_cards: 0,
      },
      {
        id: 'run-agent',
        name: 'Thesis agent',
        kind: 'agent',
        instrument: 'Gold, Silver',
        approval: 'confirm_each',
        // `limits.py` sends no `automatic_available` for an agent run: it always
        // asks (Q18), and this note is what the screen shows instead.
        approval_note:
          'Every trade the agent suggests comes to you to confirm, for the whole beta. It never places one itself, however many you have confirmed, because it reads news and pages from the open internet and a convincing suggestion is not the same as a good one.',
        confirmed_trades: 1,
        confirmed_trades_needed: 5,
        clean_days: 4,
        clean_days_needed: 7,
        missed_cards: 1,
      },
    ],
    tighten_only_note:
      'You can make a limit tighter here, and it works from the next order. Loosening one is not available in the beta.',
    tightened_at: null,
  };
}

// ---------------------------------------------------------------------------
// S28: GET /v1/orders/{order_ref}/why
// ---------------------------------------------------------------------------

/**
 * Seven sections of finished sentences, in `why.SECTIONS` order.
 *
 * Flat on purpose, because that is what the api sends. `build_trace` formats
 * every rupee figure into its sentence with `format_paise`, folds the eight
 * risk checks into the "Risk checks" section one line each, and puts the nudge
 * he was shown under "Orders and states". Filed in module-4.md section 11: a
 * rupee inside a trace line is the one rupee figure on any screen that the
 * server renders rather than `<MoneyText/>`.
 */
const TRACES: Record<string, unknown> = {
  'FT-1124-0047': {
    order_id: 'FT-1124-0047',
    cause_recorded: true,
    mode: 'rules',
    result_paise: -20_000,
    sections: [
      {
        title: 'Cause',
        lines: [
          'One of your rules fired and built this card.',
          'Your words when you wrote it: "buy silver when rsi is low".',
        ],
      },
      {
        title: 'Card',
        lines: [
          'sell Silver, most you could lose ₹200.00.',
          '30 contracts at 2x. Entry $30.42, stop $31.10, target $29.06.',
        ],
      },
      {
        title: 'Approval',
        lines: ['You approved it at 24 Nov 14:02.', 'Your receipt was saved at 24 Nov 14:02.'],
      },
      {
        title: 'Risk checks',
        lines: [
          'Check 1 passed. Silver open, no other owner, not cooling off (card build)',
          'Check 2 passed. 30 contracts from ₹200 at the stop (card build)',
          'Check 3 passed. 2x; forced close 11 times the stop away (card build)',
          'Check 4 passed. Margin spare 24% after this order (card build)',
          'Check 5 passed. 0.1% from the mark price (card build)',
          'Check 6 passed. No order from this signal yet (card build)',
          'Check 7 passed. ₹0 lost today plus ₹200 at risk (card build)',
          'Check 8 passed. 1 of 3 open, 1 of 5 today (card build)',
          'Check 1 passed. Silver open, no other owner, not cooling off (pre send)',
          'Check 4 passed. Margin spare 24% after this order (pre send)',
        ],
      },
      {
        title: 'Orders and states',
        lines: [
          'FT-1124-0047: entry, limit. Filled 12 of 30 contracts.',
          '  24 Nov 14:02: resting (placed)',
          '  24 Nov 14:02: part_filled (fill)',
          '  24 Nov 14:02: cancelled (unfilled remainder cancelled)',
          'FT-1124-0047-S: stop, stop_market',
          '  24 Nov 14:02: resting (bracket placed)',
          'FT-1124-0047-T: target, limit',
          '  24 Nov 14:02: resting (bracket placed)',
          'You were shown: this is your third silver trade today, and the last two were stopped out.',
        ],
      },
      {
        title: 'Fills and costs',
        lines: [
          'FT-1124-0047: 12 at 30.47, taker, fee ₹1.90',
          'Fees so far: ₹1.90.',
          'Funding paid so far: ₹9.00.',
        ],
      },
      {
        title: 'Result',
        lines: ['Open, and the stop is in place.', 'Where it stands now: -₹200.00.'],
      },
    ],
  },
  'FT-1209-0031': {
    order_id: 'FT-1209-0031',
    cause_recorded: true,
    mode: 'agent',
    result_paise: -4_200,
    sections: [
      {
        title: 'Cause',
        lines: [
          'Your thesis agent suggested it and you confirmed it.',
          'Wrong if: gold closes above $4,180.',
        ],
      },
      {
        title: 'Card',
        lines: [
          'sell Gold, most you could lose ₹200.00.',
          '12 contracts at 2x. Entry $4,142.80, stop $4,200.70.',
        ],
      },
      {
        title: 'Approval',
        lines: ['You approved it at 9 Dec 19:06.', 'Your receipt was saved at 9 Dec 19:06.'],
      },
      {
        title: 'Risk checks',
        lines: [
          'Check 1 passed. Gold in your mandate, open, agent owns it (card build)',
          'Check 2 passed. 12 contracts from ₹200 at the stop (card build)',
          'Check 3 passed. 2x; forced close 15 times the stop away (card build)',
          'Check 4 passed. Margin spare 31% after this order (card build)',
          'Check 5 passed. 0.2% from the mark price (card build)',
          'Check 6 passed. No order from this event slot yet (card build)',
          'Check 7 passed. ₹0 lost today plus ₹200 at risk (card build)',
          'Check 8 passed. 2 of 3 open, 1 of 5 today (card build)',
        ],
      },
      {
        title: 'Orders and states',
        lines: [
          'FT-1209-0031: entry, limit',
          '  9 Dec 19:06: filled (fill)',
          'FT-1209-0031-S: stop, stop_market',
          '  9 Dec 19:06: resting (bracket placed)',
        ],
      },
      {
        title: 'Fills and costs',
        lines: ['FT-1209-0031: 12 at 4142.80, maker, fee ₹2.40', 'Fees so far: ₹2.40.'],
      },
      {
        title: 'Result',
        lines: ['Closed. Result: -₹42.00.'],
      },
    ],
  },
  // A record with no card and no recognised transition cause. The page still
  // loads, which is the point of `cause_recorded`.
  'FT-1210-0004': {
    order_id: 'FT-1210-0004',
    cause_recorded: false,
    mode: 'none',
    result_paise: null,
    sections: [
      { title: 'Cause', lines: ['Cause not recorded.'] },
      { title: 'Card', lines: ['Cause not recorded.'] },
      { title: 'Approval', lines: ['Cause not recorded.'] },
      { title: 'Risk checks', lines: [] },
      { title: 'Orders and states', lines: ['FT-1210-0004: entry, market'] },
      { title: 'Fills and costs', lines: [] },
      { title: 'Result', lines: ['Open, and the stop is in place.'] },
    ],
  },
};

export function whyDocument(orderRef: string): unknown | undefined {
  return TRACES[orderRef.toUpperCase()];
}

export function whyOrderRefs(): string[] {
  return Object.keys(TRACES);
}

// ---------------------------------------------------------------------------
// S29-S30: GET /v1/alerts
// ---------------------------------------------------------------------------

const ALERTS = [
  {
    id: 'al-1',
    kind: 'card_needs_approval',
    severity: 'normal',
    title: 'A trade is waiting for you',
    body: 'Your gold rule found a 2% fall. The card is open for 54 more minutes.',
    at: 'Today, 05:31',
    read: false,
    held: false,
    link: '/trade/card',
  },
  {
    id: 'al-2',
    kind: 'stop_or_target_hit',
    severity: 'critical',
    title: 'A stop was hit',
    body: 'Your silver trade was stopped out.',
    at: 'Today, 04:12',
    read: false,
    // Critical: never held, even at four in the morning (N1).
    held: false,
    link: '/orders/FT-1124-0047/why',
  },
  {
    id: 'al-3',
    kind: 'card_needs_approval',
    severity: 'normal',
    title: 'A trade expired while you were asleep',
    body: 'Your gold strategy found a signal at 01:40. The card expired before you saw it.',
    at: 'Today, 01:40',
    read: true,
    held: true,
  },
  {
    id: 'al-4',
    kind: 'limit_or_guard_hit',
    severity: 'normal',
    title: 'A limit was reached',
    body: 'Your gold strategy reached its daily loss limit and stopped opening trades.',
    at: 'Yesterday, 21:04',
    read: true,
    held: false,
    link: '/limits',
  },
  {
    id: 'al-5',
    kind: 'mandate_expiring',
    severity: 'normal',
    title: 'Your agent’s permission ends in 2 days',
    body: 'Open the agent screen to renew it. Nothing can be signed from an alert.',
    at: 'Yesterday, 09:00',
    read: true,
    held: false,
    // No link on purpose: rule 15. Signing happens where he navigates to it.
  },
  {
    id: 'al-6',
    kind: 'us_close_open_positions',
    severity: 'normal',
    title: 'The US market is closing',
    body: 'You have 2 trades open. A price can jump at Monday’s open.',
    at: 'Yesterday, 02:25',
    read: true,
    held: true,
    link: '/positions',
  },
] as const;

export function alertsDocument(limit: number): unknown {
  const rows = ALERTS.slice(0, limit);
  const held = rows.filter((row) => row.held).length;
  return {
    alerts: rows,
    unread: rows.filter((row) => !row.read).length,
    // `copy.ALERTS_HELD`, filled the way the api fills it.
    held_note: held === 0 ? null : `${held} alerts held during quiet hours`,
    paused: false,
  };
}

/** `GET /v1/alerts/{id}`: the row, read, and where it opens (`open`, as the api names it). */
export function alertDocument(id: string): unknown | undefined {
  const row = ALERTS.find((alert) => alert.id === id);
  if (row === undefined) return undefined;
  return { ...row, read: true, open: 'link' in row ? row.link : null };
}

// ---------------------------------------------------------------------------
// S32: the four calls
// ---------------------------------------------------------------------------

export function meSettingsDocument(): unknown {
  return {
    paper_account: {
      starting_paise: 2_500_000,
      starting_label: '₹25,000',
      default_risk_paise: 50_000,
      reset_count: 1,
      allowed: { min_paise: 1_000_000, max_paise: 100_000_000, step_paise: 100_000 },
    },
    decide: 'Charts',
    quiet_hours: QUIET_HOURS,
    sessions: [
      {
        id: 'se-1',
        device: 'Chrome on Windows',
        signed_in_at: 'Today, 09:14',
        current: true,
      },
      {
        id: 'se-2',
        device: 'Installed app on Android',
        signed_in_at: 'Yesterday, 22:40',
        current: false,
      },
    ],
    devices: [{ id: 'pu-1', device: 'Installed app on Android' }],
    terms_version: '2026-10-01',
  };
}

export function accessLogDocument(): unknown {
  return {
    entries: [
      { at: 'Today, 09:14', who: 'You', what: 'Signed in', why: 'from Chrome on Windows' },
      {
        at: 'Yesterday, 18:02',
        who: 'Fortitude admin',
        what: 'Looked at your open positions',
        why: 'checking that every position had a stop',
      },
      {
        at: '5 Nov, 11:20',
        who: 'You',
        what: 'Downloaded your trades',
        why: '34 rows, all closed trades',
      },
    ],
  };
}

export function paperAccountDocument(): unknown {
  return { starting_paise: 2_500_000, default_risk_paise: 50_000, reset_count: 1 };
}

export function exportDocument(): unknown {
  return {
    // `copy.EXPORT_TAX_NOTE` and `copy.EXPORT_STILL_OPEN`, verbatim.
    tax_note:
      'Fortitude does not work out tax. These are paper trades with virtual money. The file keeps the same layout so it can be handed to an accountant.',
    open_note: '2 positions are still open.',
  };
}

export function tradingStatusDocument(): unknown {
  // Not paused, so the shell shows no banner. `copy.TRADING_PAUSED_BANNER` and
  // `copy.TRADING_PAUSED` are what arrive when it is.
  return { paused: false, banner: null, message: null };
}
