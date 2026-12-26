/**
 * What the write endpoints answer, decoded without trust.
 *
 * A write is only ever shown as done when the answer is exactly the shape the
 * api sends for success. Anything else - a different status word, a missing
 * id, a figure that is not an integer - decodes to `null`, and the screen says
 * it cannot tell whether the change happened.
 */

type Rec = Record<string, unknown>;

function rec(value: unknown): Rec | null {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Rec)
    : null;
}

function whole(value: unknown): number | null {
  return typeof value === 'number' && Number.isSafeInteger(value) ? value : null;
}

/** `POST /v1/admin/access-requests/{id}/approve` and `.../decline`. */
export function decodeRequestDecision(
  body: unknown,
  want: 'approved' | 'declined',
  requestId: string,
): true | null {
  const r = rec(body);
  return r !== null && r.status === want && r.request_id === requestId ? true : null;
}

/**
 * `POST /v1/admin/access-requests/{id}/approve`: how he will get in.
 *
 * `email` - the invite was emailed (the default). `passcode` - the beta
 * passcode is on, so nothing was emailed and approval made his account;
 * `account_ready: false` means an earlier, revoked account holds that address
 * and nobody was let in.
 */
export type ApprovalDelivery = 'email' | 'passcode-ready' | 'passcode-blocked';

export function decodeApproval(body: unknown, requestId: string): ApprovalDelivery | null {
  if (decodeRequestDecision(body, 'approved', requestId) !== true) return null;
  const r = rec(body);
  if (r === null) return null;
  // An api from before the passcode existed sends no `delivery`: that was email.
  if (r.delivery === undefined || r.delivery === 'email') return 'email';
  if (r.delivery !== 'passcode') return null;
  if (r.account_ready === true) return 'passcode-ready';
  if (r.account_ready === false) return 'passcode-blocked';
  return null;
}

/** What an approval did, and his own activation code where the api gives each trader one (ADR 0014). */
export interface AccessApproval {
  delivery: ApprovalDelivery;
  /** Null while the code is shared, or from an api without personal codes. */
  code: string | null;
}

export function decodeApprovalWithCode(body: unknown, requestId: string): AccessApproval | null {
  const delivery = decodeApproval(body, requestId);
  if (delivery === null) return null;
  const code = rec(body)?.activation_code;
  return { delivery, code: typeof code === 'string' && code !== '' ? code : null };
}

/** `POST /v1/admin/users/{id}/revoke`. */
export function decodeRevoked(body: unknown, userId: string): { sessionsEnded: number } | null {
  const r = rec(body);
  if (r === null || r.status !== 'revoked' || r.user_id !== userId) return null;
  const ended = whole(r.sessions_ended);
  return ended === null || ended < 0 ? null : { sessionsEnded: ended };
}

const CLOCK = /^([01]\d|2[0-3]):[0-5]\d$/;

/** `PUT /v1/me/quiet-hours`. */
export function decodeQuietHours(body: unknown): { from: string; to: string } | null {
  const r = rec(body);
  if (r === null) return null;
  const { start, end } = r;
  return typeof start === 'string' &&
    typeof end === 'string' &&
    CLOCK.test(start) &&
    CLOCK.test(end)
    ? { from: start, to: end }
    : null;
}

export interface ResetPreview {
  newPaise: string;
  resultPaise: string;
  message: string;
  openPositions: { label: string; resultPaise: string }[];
  needsPositionConfirm: boolean;
  /** His per-trade limit on the new amount (same percentage). Null from an older api. */
  perTradeAfterPaise: string | null;
}

/** `POST /v1/paper-account/reset` without `confirm`: what it would do. */
export function decodeResetPreview(body: unknown): ResetPreview | null {
  const r = rec(body);
  if (r === null || r.needs_confirm !== true) return null;
  const newPaise = whole(r.new_paise);
  const result = whole(r.result_paise);
  const open = r.open_positions;
  if (newPaise === null || result === null || typeof r.message !== 'string') return null;
  if (!Array.isArray(open) || typeof r.needs_position_confirm !== 'boolean') return null;
  const positions: ResetPreview['openPositions'] = [];
  for (const item of open) {
    const p = rec(item);
    const resultPaise = p === null ? null : whole(p.result_paise);
    if (p === null || typeof p.label !== 'string' || resultPaise === null) return null;
    positions.push({ label: p.label, resultPaise: String(resultPaise) });
  }
  return {
    newPaise: String(newPaise),
    resultPaise: String(result),
    message: r.message,
    openPositions: positions,
    needsPositionConfirm: r.needs_position_confirm,
    perTradeAfterPaise:
      whole(r.per_trade_after_paise) === null ? null : String(r.per_trade_after_paise),
  };
}

export interface ResetDone {
  startingPaise: string;
  resetCount: number;
  positionsClosed: number;
}

/** `POST /v1/paper-account/reset` with `confirm`: what it did. */
export function decodeResetDone(body: unknown): ResetDone | null {
  const r = rec(body);
  if (r === null || r.needs_confirm !== false) return null;
  const starting = whole(r.starting_paise);
  const count = whole(r.reset_count);
  const closed = whole(r.positions_closed);
  if (starting === null || starting <= 0 || count === null || count < 1 || closed === null) {
    return null;
  }
  return { startingPaise: String(starting), resetCount: count, positionsClosed: closed };
}

/** `POST /v1/habit-profile/clear`. */
export function decodeHabitCleared(body: unknown): { total: number; message: string } | null {
  const r = rec(body);
  if (r === null) return null;
  const total = whole(r.total);
  if (total === null || total < 0 || typeof r.message !== 'string' || r.message === '') {
    return null;
  }
  return { total, message: r.message };
}

export type TightenKey = 'per_trade' | 'day' | 'open' | 'trades';

export interface Tightened {
  limit: TightenKey;
  /** Integer paise when `money`, else a count, as a string. */
  old: string;
  new: string;
  money: boolean;
  version: number;
  signedAt: string;
  message: string;
}

/** `PUT /v1/limits`: the version that now applies, in the server's own figures. */
export function decodeTightened(body: unknown): Tightened | null {
  const r = rec(body);
  if (r === null) return null;
  const keys: TightenKey[] = ['per_trade', 'day', 'open', 'trades'];
  const limit = keys.find((k) => k === r.limit);
  const old = whole(r.old);
  const now = whole(r.new);
  const version = whole(r.version);
  if (limit === undefined || old === null || now === null || version === null) return null;
  if (now >= old || typeof r.money !== 'boolean' || typeof r.signed_at !== 'string') return null;
  if (typeof r.message !== 'string' || r.message === '') return null;
  return {
    limit,
    old: String(old),
    new: String(now),
    money: r.money,
    version,
    signedAt: r.signed_at,
    message: r.message,
  };
}
