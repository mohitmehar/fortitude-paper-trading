/**
 * Stand-in responses for S33, in the api's shape.
 *
 * Five documents, because S33 is five calls: health, the pending access
 * requests, the traders, the kill switch and the AI cost. Written out rather
 * than encoded from `lib/fixtures/admin.ts`, because the api's shapes here are
 * a long way from what Module 4 assumed - `signals` carry a stable `key` and a
 * four-value `status` with no bar text, `fidelity_alerts` can be null, and the
 * AI cost is keyed by task - and an encoder would have had to invent most of it
 * anyway.
 *
 * Rule 3 and Z1: there is no model output anywhere in the cost document and no
 * field for one, the same as `admin_reports.ai_cost`, which never selects
 * `ai_calls.output`.
 */

export function adminHealthDocument(): unknown {
  return {
    refresh_seconds: 10,
    // Silver's feed is stale, so this is false: red or unknown is not ok.
    ok: false,
    signals: [
      { key: 'unprotected', label: 'Unprotected positions', status: 'green', value: '0' },
      { key: 'engine', label: 'Engine', status: 'green', value: '3 s ago' },
      { key: 'worker', label: 'Worker', status: 'green', value: '11 s ago' },
      { key: 'reconcile', label: 'Last reconcile', status: 'green', value: '6 s ago' },
      { key: 'feed:GOLD', label: 'Price age GOLD', status: 'green', value: '1 s', paused: false },
      // Over the red bar: new entries on silver are refused (rule 11).
      { key: 'feed:SILVER', label: 'Price age SILVER', status: 'red', value: '41 s', paused: true },
      { key: 'alert_queue', label: 'Oldest waiting alert', status: 'green', value: '4 s' },
      {
        key: 'devices_failing',
        label: 'Devices failing to receive alerts',
        status: 'amber',
        value: '2',
      },
      // The source does not exist yet, so it is unknown and never green.
      {
        key: 'causes',
        label: 'Orders with no recorded cause',
        status: 'unknown',
        value: 'no data',
      },
    ],
    fidelity_alerts: [
      {
        at: '7 Nov, 14:22',
        instrument: 'Silver',
        kind: 'fill price',
        difference: 'Replay filled 0.4 bp worse than the recorded order book',
        resolved: false,
      },
      {
        at: '6 Nov, 09:05',
        instrument: 'Gold',
        kind: 'funding',
        difference: 'Charged 0.9% more funding than the recorded rate over 8 hours',
        resolved: true,
      },
    ],
    traders: [
      {
        id: 't1',
        name: 'Trader 1',
        last_active: '2 minutes ago',
        open_positions: 2,
        all_protected: true,
        missed_cards: 3,
      },
      {
        id: 't2',
        name: 'Trader 2',
        last_active: 'Yesterday, 23:40',
        open_positions: 1,
        all_protected: false,
        missed_cards: 0,
      },
      {
        id: 't3',
        name: 'Trader 3',
        last_active: null,
        open_positions: 0,
        all_protected: true,
        missed_cards: 0,
      },
    ],
    traders_note: null,
  };
}

/** `GET /v1/admin/access-requests`: who is waiting, and the count against 10. */
export function accessRequestsDocument(): unknown {
  return {
    requests: [
      {
        id: 'ar-1',
        name: 'Asha K',
        email: 'asha@example.com',
        mobile: '+919812345678',
        note: 'I trade gold on another app and want to practise sizing properly.',
        status: 'pending',
        requested_at: '7 Nov, 08:12',
        decided_at: null,
      },
      {
        id: 'ar-2',
        name: 'Ravi M',
        email: 'ravi@example.com',
        mobile: '+919898765432',
        note: 'Been reading about perps. No real money, which is why I want this one.',
        status: 'pending',
        requested_at: '6 Nov, 21:40',
        decided_at: null,
      },
    ],
    traders: { active: 8, of: 10 },
  };
}

/** `GET /v1/admin/users`: `{ users: [...] }`, which is what the route returns. */
export function adminUsersDocument(): unknown {
  return {
    users: [
      {
        id: 't1',
        email: 'trader1@example.com',
        name: 'Trader 1',
        role: 'trader',
        status: 'active',
        activation_code: 'KX4T-9QMP',
      },
      {
        id: 't2',
        email: 'trader2@example.com',
        name: 'Trader 2',
        role: 'trader',
        status: 'active',
      },
      {
        id: 't3',
        email: 'trader3@example.com',
        name: 'Trader 3',
        role: 'trader',
        status: 'revoked',
      },
    ],
  };
}

export function killStatusDocument(): unknown {
  return { engaged: false, reason: null, engaged_at: null };
}

export function aiCostDocument(): unknown {
  return {
    traders: [
      {
        user_id: 't1',
        name: 'Trader 1',
        today_paise: 4_100,
        week_paise: 21_400,
        total_paise: 78_900,
        tasks: {
          readback: { today_paise: 2_600, week_paise: 12_900, total_paise: 44_100, calls: 31 },
          agent_decision: { today_paise: 1_100, week_paise: 6_200, total_paise: 24_800, calls: 12 },
          tagging: { today_paise: 400, week_paise: 2_300, total_paise: 10_000, calls: 48 },
        },
        status: 'green',
        today: '₹41.00',
        week: '₹214.00',
        total: '₹789.00',
        cap_note: null,
      },
      {
        user_id: 't3',
        name: 'Trader 3',
        today_paise: 4_200,
        week_paise: 14_900,
        total_paise: 33_100,
        tasks: {
          readback: { today_paise: 3_000, week_paise: 10_100, total_paise: 22_400, calls: 27 },
          tagging: { today_paise: 1_200, week_paise: 4_800, total_paise: 10_700, calls: 51 },
        },
        // 84% of the daily cap: amber, decided by the server.
        status: 'amber',
        today: '₹42.00',
        week: '₹149.00',
        total: '₹331.00',
        cap_note: null,
      },
      {
        user_id: 't2',
        name: 'Trader 2',
        today_paise: 5_000,
        week_paise: 18_200,
        total_paise: 51_300,
        tasks: {
          readback: { today_paise: 3_900, week_paise: 13_100, total_paise: 36_000, calls: 44 },
          explanation: { today_paise: 1_100, week_paise: 5_100, total_paise: 15_300, calls: 19 },
        },
        status: 'red',
        today: '₹50.00',
        week: '₹182.00',
        total: '₹513.00',
        cap_note: 'At cap: ₹50.00 of ₹50.00',
      },
    ],
    daily_cap_paise: 5_000,
    totals: {
      week_paise: 54_500,
      active_traders: 4,
      // Over the bake-off bar, so the screen has to say so.
      per_active_trader_week_paise: 13_625,
      per_active_trader_week: '₹136.25',
      bar_paise: 10_000,
      within_bar: false,
    },
  };
}
