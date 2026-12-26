/**
 * S33, from the api's JSON to the screens' types.
 *
 * Five routes, because the screen is five calls. Two things the decoders here
 * refuse to smooth over:
 *
 * - **`status: 'unknown'` stays unknown.** `evaluate_health` uses it for a
 *   source that does not exist yet, and a missing source read as green is the
 *   whole failure the health panel exists to catch.
 * - **`fidelity_alerts: null` stays null.** "The replay job has never run" and
 *   "the replay job found nothing" are different facts, and an empty array for
 *   both would lose the difference.
 */

import type {
  AccessRequest,
  AccessRequestsResponse,
  AdminHealthResponse,
  AdminUser,
  AiCostResponse,
  AiCostRow,
  FidelityAlert,
  HealthSignal,
  KillSwitch,
  TraderRow,
} from '../../wire/admin';
import {
  arr,
  bool,
  boolOr,
  int,
  intOr,
  list,
  nullableBool,
  nullableText,
  obj,
  oneOf,
  optPaise,
  optText,
  paise,
  raw,
  text,
  type WireObject,
} from '../wire';

const HEALTH_STATUS = ['green', 'amber', 'red', 'unknown'] as const;
const COST_STATUS = ['green', 'amber', 'red'] as const;

function signal(row: WireObject, path: string): HealthSignal {
  return {
    key: raw(row.key, `${path}.key`),
    label: text(row.label, `${path}.label`),
    value: text(row.value, `${path}.value`),
    status: oneOf(row.status, `${path}.status`, HEALTH_STATUS),
    paused: row.paused === undefined ? undefined : boolOr(row.paused, `${path}.paused`, false),
  };
}

function fidelity(row: WireObject, path: string): FidelityAlert {
  return {
    at: raw(row.at, `${path}.at`),
    instrument: text(row.instrument, `${path}.instrument`),
    kind: text(row.kind, `${path}.kind`),
    difference: text(row.difference, `${path}.difference`),
    resolved: boolOr(row.resolved, `${path}.resolved`, false),
  };
}

function trader(row: WireObject, path: string): TraderRow {
  return {
    id: raw(row.id, `${path}.id`),
    name: text(row.name, `${path}.name`),
    lastActive: nullableText(row.last_active, `${path}.last_active`),
    openPositions: intOr(row.open_positions, `${path}.open_positions`, 0),
    allProtected: boolOr(row.all_protected, `${path}.all_protected`, false),
    missedCards: intOr(row.missed_cards, `${path}.missed_cards`, 0),
  };
}

export function decodeAdminHealth(value: unknown): AdminHealthResponse {
  const body = obj(value, 'health');
  const alerts = body.fidelity_alerts;
  return {
    ok: boolOr(body.ok, 'health.ok', false),
    refreshSeconds: intOr(body.refresh_seconds, 'health.refresh_seconds', 10),
    signals: list(body.signals, 'health.signals', signal),
    // Null means the replay job has never run. Not the same as "none found".
    fidelityAlerts:
      alerts === undefined || alerts === null
        ? null
        : arr(alerts, 'health.fidelity_alerts').map((row, i) =>
            fidelity(obj(row, `health.fidelity_alerts[${i}]`), `health.fidelity_alerts[${i}]`),
          ),
    traders: list(body.traders, 'health.traders', trader),
    tradersNote: optText(body.traders_note, 'health.traders_note'),
  };
}

// ---------------------------------------------------------------------------

function request(row: WireObject, path: string): AccessRequest {
  return {
    id: raw(row.id, `${path}.id`),
    name: text(row.name, `${path}.name`),
    email: raw(row.email, `${path}.email`),
    mobile: raw(row.mobile, `${path}.mobile`),
    // His own words. Scrubbed like any other display string, and rendered as
    // text by the screen, never as markup.
    note: text(row.note, `${path}.note`),
    status: raw(row.status, `${path}.status`),
    requestedAt: raw(row.requested_at, `${path}.requested_at`),
    decidedAt: nullableText(row.decided_at, `${path}.decided_at`),
  };
}

export function decodeAccessRequests(value: unknown): AccessRequestsResponse {
  const body = obj(value, 'access_requests');
  const traders = obj(body.traders, 'access_requests.traders');
  return {
    requests: list(body.requests, 'access_requests.requests', request),
    activeTraders: int(traders.active, 'access_requests.traders.active'),
    betaCap: int(traders.of, 'access_requests.traders.of'),
  };
}

/** `GET /v1/admin/users` answers `{ users: [...] }` (`admin_users` in `routes.py`). */
export function decodeAdminUsers(value: unknown): AdminUser[] {
  return arr(obj(value, 'users').users, 'users').map((row, i) => {
    const user = obj(row, `users[${i}]`);
    return {
      id: raw(user.id, `users[${i}].id`),
      email: raw(user.email, `users[${i}].email`),
      name: text(user.name, `users[${i}].name`),
      role: raw(user.role, `users[${i}].role`),
      status: raw(user.status, `users[${i}].status`),
      // Absent from an api without personal codes.
      activationCode: nullableText(user.activation_code ?? null, `users[${i}].activation_code`),
    };
  });
}

export function decodeKillSwitch(value: unknown): KillSwitch {
  const body = obj(value, 'kill');
  return {
    engaged: bool(body.engaged, 'kill.engaged'),
    reason: nullableText(body.reason, 'kill.reason'),
    engagedAt: nullableText(body.engaged_at, 'kill.engaged_at'),
  };
}

// ---------------------------------------------------------------------------

function costRow(row: WireObject, path: string): AiCostRow {
  const tasks = obj(row.tasks, `${path}.tasks`);
  return {
    userId: raw(row.user_id, `${path}.user_id`),
    name: text(row.name, `${path}.name`),
    todayPaise: paise(row.today_paise, `${path}.today_paise`),
    weekPaise: paise(row.week_paise, `${path}.week_paise`),
    totalPaise: paise(row.total_paise, `${path}.total_paise`),
    // `tasks` is keyed by task name on the wire; a list is what a table needs.
    tasks: Object.entries(tasks).map(([task, figures]) => {
      const where = `${path}.tasks.${task}`;
      const cell = obj(figures, where);
      return {
        task,
        todayPaise: paise(cell.today_paise, `${where}.today_paise`),
        weekPaise: paise(cell.week_paise, `${where}.week_paise`),
        totalPaise: paise(cell.total_paise, `${where}.total_paise`),
        calls: intOr(cell.calls, `${where}.calls`, 0),
      };
    }),
    status: oneOf(row.status, `${path}.status`, COST_STATUS),
    capNote: optText(row.cap_note, `${path}.cap_note`),
  };
}

export function decodeAiCost(value: unknown): AiCostResponse {
  const body = obj(value, 'ai_cost');
  const totals = obj(body.totals, 'ai_cost.totals');
  return {
    rows: list(body.traders, 'ai_cost.traders', costRow),
    dailyCapPaise: paise(body.daily_cap_paise, 'ai_cost.daily_cap_paise'),
    weekPaise: paise(totals.week_paise, 'ai_cost.totals.week_paise'),
    activeTraders: intOr(totals.active_traders, 'ai_cost.totals.active_traders', 0),
    perActiveTraderWeekPaise:
      optPaise(
        totals.per_active_trader_week_paise,
        'ai_cost.totals.per_active_trader_week_paise',
      ) ?? null,
    barPaise: paise(totals.bar_paise, 'ai_cost.totals.bar_paise'),
    withinBar: nullableBool(totals.within_bar, 'ai_cost.totals.within_bar'),
  };
}
