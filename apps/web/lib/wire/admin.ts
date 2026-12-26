/**
 * The shapes S33 and S34 read (Module 6: admin and the bake-off readout).
 *
 * Two constraints shape these types:
 *
 * - **The AI-cost view never reads the stored model output.** There is no field
 *   here for it, so a screen cannot show one even by accident (Z1, and rule 3's
 *   "nothing the model wrote is fed back"). `admin_reports.ai_cost` selects
 *   costs and call counts and never `ai_calls.output`.
 * - **The readout is one SQL query.** Every cell is a value that query returns,
 *   including the "n<3" placeholder, so the page does no joining and no
 *   arithmetic of its own.
 *
 * **S33 is five calls, not one.** `docs/schema-requests/module-4.md` section 10
 * found that the screen showed pending requests and approved traders on one tab
 * when the api has two routes for them, and that the kill switch has its own.
 * So: `/v1/admin/health`, `/v1/admin/access-requests`, `/v1/admin/users`,
 * `/v1/admin/kill` and `/v1/admin/ai-cost`, each with its own type below.
 */

import type { Paise } from '../contracts';

// ---------------------------------------------------------------------------
// S33: GET /v1/admin/health
// ---------------------------------------------------------------------------

/**
 * One health row.
 *
 * `status` carries **four** values, not two. `unknown` is the one worth having:
 * `evaluate_health` uses it for a source that does not exist yet, and a source
 * that is missing must never read as green. The screen says the word as well as
 * using the colour.
 */
export interface HealthSignal {
  /** Stable: `unprotected`, `engine`, `worker`, `reconcile`, `feed:GOLD`, … */
  key: string;
  label: string;
  /** Pre-formatted: "0", "4 s ago", "no heartbeat". */
  value: string;
  status: 'green' | 'amber' | 'red' | 'unknown';
  /** On a feed row: the price is too old to open anything on (rule 11). */
  paused?: boolean;
}

/** Module 2's replay job writes these when a fill, fee or funding differs. */
export interface FidelityAlert {
  at: string;
  instrument: string;
  kind: string;
  /** "fill 0.4 bp worse than the recorded book". */
  difference: string;
  resolved: boolean;
}

export interface TraderRow {
  id: string;
  name: string;
  /** Null for a trader who has never been active. */
  lastActive: string | null;
  openPositions: number;
  allProtected: boolean;
  missedCards: number;
}

export interface AdminHealthResponse {
  /** False when any signal is red or unknown. The server decides. */
  ok: boolean;
  refreshSeconds: number;
  signals: HealthSignal[];
  /**
   * Null when the replay job has never run - which is not the same as "no
   * differences found", and the screen says so.
   */
  fidelityAlerts: FidelityAlert[] | null;
  traders: TraderRow[];
  /** Set when no trader has been active: shown instead of an empty table. */
  tradersNote?: string;
}

// ---------------------------------------------------------------------------
// S33: GET /v1/admin/access-requests, and GET /v1/admin/users
// ---------------------------------------------------------------------------

export interface AccessRequest {
  id: string;
  name: string;
  email: string;
  /** +91 format. */
  mobile: string;
  /** His one line, up to 200 characters. Shown as text, never as markup. */
  note: string;
  status: string;
  requestedAt: string;
  decidedAt: string | null;
}

export interface AccessRequestsResponse {
  requests: AccessRequest[];
  /** "8 of 10": a plain counter, not a hard block (G1, discuss 2). */
  activeTraders: number;
  betaCap: number;
}

export interface AdminUser {
  id: string;
  email: string;
  name: string;
  role: string;
  status: string;
  /** His own activation code (ADR 0014); null while codes are shared or he cannot use one. */
  activationCode: string | null;
}

// ---------------------------------------------------------------------------
// S33: GET /v1/admin/kill
// ---------------------------------------------------------------------------

export interface KillSwitch {
  engaged: boolean;
  reason: string | null;
  engagedAt: string | null;
}

// ---------------------------------------------------------------------------
// S33: GET /v1/admin/ai-cost
// ---------------------------------------------------------------------------

export interface AiCostTask {
  task: string;
  todayPaise: Paise;
  weekPaise: Paise;
  totalPaise: Paise;
  calls: number;
}

export interface AiCostRow {
  userId: string;
  name: string;
  todayPaise: Paise;
  weekPaise: Paise;
  totalPaise: Paise;
  /** read-back, agent decision, explanation, tagging. */
  tasks: AiCostTask[];
  /** Amber at 80% of the daily cap, red at 100%. The server decides which. */
  status: 'green' | 'amber' | 'red';
  /** Set at the cap: "At cap: ₹50 of ₹50". */
  capNote?: string;
}

export interface AiCostResponse {
  rows: AiCostRow[];
  /** D4: Rs 50 a trader a day. */
  dailyCapPaise: Paise;
  weekPaise: Paise;
  activeTraders: number;
  /** Null with no active traders: there is no per-trader figure to give. */
  perActiveTraderWeekPaise: Paise | null;
  /** The bake-off bar: under Rs 100 per active trader per week. */
  barPaise: Paise;
  /** Null when there is nothing to judge. */
  withinBar: boolean | null;
}

// ---------------------------------------------------------------------------
// S34: the bake-off readout
// ---------------------------------------------------------------------------

/** The five modes that are rows. `news` and `link_image` are starting points. */
export type BakeoffMode = 'manual' | 'chart' | 'rules' | 'agent' | 'strategy';

export interface BakeoffSignal {
  id: 'repeat_use' | 'completion' | 'clarity' | 'missed_approvals' | 'safety' | 'cost';
  label: string;
  /** Pre-formatted, or null when there is no data. */
  value: string | null;
  /** Null when the bar cannot be judged yet. */
  passes: boolean | null;
  /** "4+ of 10", "60%+", "zero". */
  bar: string;
}

export interface BakeoffRow {
  mode: BakeoffMode;
  label: string;
  signals: BakeoffSignal[];
  /**
   * One cell per starting point, value only: no pass or fail by cell. "n<3"
   * where fewer than 3 traders are behind it.
   */
  byStartingPoint: Record<string, string>;
  /** Set when the mode failed two bars, or had a safety incident. */
  flag?: string;
  /** Typed by the admin, the one figure not from events. Null when not entered. */
  fixHours: number | null;
}

/**
 * **Still on a fixture.** `GET /v1/admin/bakeoff` is real, and its shape is a
 * long way from this one: `build_bakeoff` sends `rows[{mode, cells, bars,
 * failed_bars, flagged, hours_note}]` with the starting points as the keys of
 * `cells`, one `warning` rather than a list, and no `label` per mode, no
 * `signals` array and no list of starting points. Reshaping S34 against it is
 * filed in `docs/schema-requests/module-4.md` section 11 rather than guessed
 * at here, because every cell on that screen is a bake-off decision and a
 * wrong one is worse than a late one.
 */
export interface BakeoffResponse {
  from: string;
  to: string;
  startingPoints: { id: string; label: string }[];
  rows: BakeoffRow[];
  /** "12 events without a starting point". */
  warnings: string[];
  /** Nothing is dropped in the beta, so a flag is information (Z3 step 4). */
  flagNote: string;
}
