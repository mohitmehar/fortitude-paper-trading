/**
 * The write actions a trader or an admin can take, from a client component.
 *
 * One rule runs through all of them: **success is only what the server
 * confirmed.** Each function returns `{ ok: true, value }` when the api
 * answered 2xx with exactly the shape it sends on success, and
 * `{ ok: false, message }` otherwise - with the api's own sentence when it sent
 * one, and a plain "nothing was changed" when it did not. It never throws and
 * it never returns a value the server did not send, so a screen has nothing to
 * show as done except what is done.
 *
 * An answer that is 2xx but unreadable is its own message: the change may have
 * happened and the screen cannot say, so it says that.
 */

import {
  decodePlaced,
  decodePositionList,
  type PlacedView,
  type PositionRow,
} from './decode/trade';
import {
  decodeCloseAllDone,
  decodeClosePreview,
  decodeResumed,
  decodeStopReceipt,
  decodeStopState,
  type CloseAllDone,
  type ClosePreview,
  type Resumed,
  type StopReceipt,
  type StopState,
} from './decode/stop';
import {
  decodeClosedOne,
  decodeCloseOnePreview,
  decodeEntryCancelled,
  decodeStopMoved,
  decodeStopPreview,
  type StopPreviewView,
  type ClosedOne,
  type CloseOnePreview,
  type EntryCancelledView,
  type StopMovedView,
} from './decode/exits';
import {
  decodeApprovalWithCode,
  decodeHabitCleared,
  decodeQuietHours,
  decodeRequestDecision,
  decodeResetDone,
  decodeResetPreview,
  decodeRevoked,
  type AccessApproval,
  decodeTightened,
  type ResetDone,
  type TightenKey,
  type Tightened,
  type ResetPreview,
} from './decode/actions';

import {
  decodeNudgeChoice,
  decodeNudgeFewer,
  type NudgeActionName,
  type NudgeChoiceDone,
} from './decode/nudges';
import type { NudgePattern } from '../contracts';
import { decodeMandatePreview, decodeMandateSigned } from './decode/agent';
import { decodeSwitchedOn } from './decode/marketplace';
import type { MandatePreview, MandateSigned } from '../wire/agent';
import type { Approval, SwitchedOn } from '../wire/marketplace';
import type { RunSwitched } from '../wire/rules';
import type { PreviewResponse } from '../contracts';
import { decodeRunSwitched } from './decode/rules';

export type Outcome<T> = { ok: true; value: T } | { ok: false; message: string };

const NOT_CHANGED = 'That did not go through. Nothing was changed.';
const UNREADABLE =
  'The server answered, but this app could not read the answer, so it cannot say whether that worked. Check before you try again.';

/**
 * The server's own sentence, in either shape it sends one.
 *
 * `{ error: { code, message } }` is what the api's own handler writes
 * (`service_error_handler`), and it is the shape that carries every sentence
 * the risk engine, the trade service and STOP word for a trader. Only `detail`
 * was read here before, which is FastAPI's default for a bare `HTTPException`,
 * so every one of those sentences was dropped and the screen fell back to
 * "That did not go through" - least helpful exactly when the server had taken
 * the trouble to say why.
 */
async function sentenceOf(response: Response): Promise<string | undefined> {
  try {
    const body: unknown = await response.json();
    if (typeof body !== 'object' || body === null) return undefined;
    if ('error' in body) {
      const error = (body as { error: unknown }).error;
      if (typeof error === 'object' && error !== null && 'message' in error) {
        const message = (error as { message: unknown }).message;
        if (typeof message === 'string' && message !== '') return message;
      }
    }
    if ('detail' in body) {
      const detail = (body as { detail: unknown }).detail;
      if (typeof detail === 'string' && detail !== '') return detail;
    }
  } catch {
    // No sentence. The caller falls back to the plain one.
  }
  return undefined;
}

async function send<T>(
  method: 'POST' | 'PUT',
  path: string,
  body: unknown,
  read: (answer: unknown) => T | null,
): Promise<Outcome<T>> {
  let response: Response;
  try {
    response = await fetch(path, {
      method,
      headers: { 'content-type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: 'no-store',
    });
  } catch {
    return { ok: false, message: NOT_CHANGED };
  }
  if (!response.ok) {
    return { ok: false, message: (await sentenceOf(response)) ?? NOT_CHANGED };
  }
  let answer: unknown;
  try {
    answer = await response.json();
  } catch {
    return { ok: false, message: UNREADABLE };
  }
  const value = read(answer);
  return value === null ? { ok: false, message: UNREADABLE } : { ok: true, value };
}

const id = (value: string): string => encodeURIComponent(value);

// --- admin ------------------------------------------------------------------

export function approveRequest(requestId: string): Promise<Outcome<AccessApproval>> {
  return send('POST', `/api/v1/admin/access-requests/${id(requestId)}/approve`, undefined, (a) =>
    decodeApprovalWithCode(a, requestId),
  );
}

export function declineRequest(requestId: string): Promise<Outcome<true>> {
  return send('POST', `/api/v1/admin/access-requests/${id(requestId)}/decline`, undefined, (a) =>
    decodeRequestDecision(a, 'declined', requestId),
  );
}

export function revokeUser(userId: string): Promise<Outcome<{ sessionsEnded: number }>> {
  return send('POST', `/api/v1/admin/users/${id(userId)}/revoke`, undefined, (a) =>
    decodeRevoked(a, userId),
  );
}

function decodeKillAnswer(
  a: unknown,
  engaged: boolean,
): { engaged: boolean; tradersAlerted: number } | null {
  if (typeof a !== 'object' || a === null) return null;
  const r = a as { engaged?: unknown; traders_alerted?: unknown };
  return r.engaged === engaged && typeof r.traders_alerted === 'number'
    ? { engaged, tradersAlerted: r.traders_alerted }
    : null;
}

/**
 * The global kill switch (Z1): halts every strategy and agent for every trader
 * and cancels waiting entries. Stops and targets stay. Audited by the api.
 */
export function engageKill(
  reason: string | null,
): Promise<Outcome<{ engaged: boolean; tradersAlerted: number }>> {
  return send('POST', '/api/v1/admin/kill', { reason }, (a) => decodeKillAnswer(a, true));
}

/** Release it. The reason is required; nothing restarts by itself. */
export function releaseKill(
  reason: string,
): Promise<Outcome<{ engaged: boolean; tradersAlerted: number }>> {
  return send('POST', '/api/v1/admin/kill/release', { reason }, (a) => decodeKillAnswer(a, false));
}

// --- settings ---------------------------------------------------------------

export function saveQuietHours(
  from: string,
  to: string,
): Promise<Outcome<{ from: string; to: string }>> {
  return send('PUT', '/api/v1/me/quiet-hours', { start: from, end: to }, decodeQuietHours);
}

/** Step one: ask what a reset would do. Nothing changes. */
export function previewPaperReset(amountRupees: number): Promise<Outcome<ResetPreview>> {
  return send(
    'POST',
    '/api/v1/paper-account/reset',
    { amount_rupees: amountRupees },
    decodeResetPreview,
  );
}

/** Step two: do it, after he has seen the figure. */
export function confirmPaperReset(
  amountRupees: number,
  confirmPositions: boolean,
): Promise<Outcome<ResetDone>> {
  return send(
    'POST',
    '/api/v1/paper-account/reset',
    { amount_rupees: amountRupees, confirm: true, confirm_positions: confirmPositions },
    decodeResetDone,
  );
}

/**
 * Make one account limit tighter (`PUT /v1/limits`). `value` is integer paise
 * for a rupee limit and a count otherwise, as a string of digits. The server
 * refuses anything looser with one sentence, which is what comes back.
 */
export function tightenLimit(limit: TightenKey, value: string): Promise<Outcome<Tightened>> {
  if (!/^\d+$/.test(value)) return Promise.resolve({ ok: false, message: NOT_CHANGED });
  return send('PUT', '/api/v1/limits', { limit, value: Number(value) }, decodeTightened);
}

/** A note to the team (`POST /v1/feedback`). Stored; never sent anywhere else. */
export function sendFeedback(note: {
  message: string;
  screen: string | null;
  path: string | null;
  contactOk: boolean;
}): Promise<Outcome<{ message: string }>> {
  return send(
    'POST',
    '/api/v1/feedback',
    {
      message: note.message,
      screen: note.screen,
      path: note.path,
      contact_ok: note.contactOk,
    },
    (a) => {
      const m = a !== null && typeof a === 'object' ? (a as { message?: unknown }).message : null;
      return typeof m === 'string' && m !== '' ? { message: m } : null;
    },
  );
}

/**
 * His answer to "How do you decide?" (G5). The server sets his home screen
 * from it and answers with the route it chose, which is all this returns.
 */
export function savePreferences(decide: string): Promise<Outcome<{ home: string }>> {
  return send('PUT', '/api/v1/me/preferences', { decide }, (a) => {
    const route = a !== null && typeof a === 'object' ? (a as { route?: unknown }).route : null;
    const home =
      route !== null && typeof route === 'object' ? (route as { home?: unknown }).home : null;
    return typeof home === 'string' ? { home } : null;
  });
}

/**
 * Sign one of his other devices out. The api answers 204 with no body; a 404
 * means that session was not his or had already ended.
 */
export async function endSession(sessionId: string): Promise<Outcome<true>> {
  let response: Response;
  try {
    response = await fetch(`/api/v1/me/sessions/${id(sessionId)}`, {
      method: 'DELETE',
      cache: 'no-store',
    });
  } catch {
    return { ok: false, message: NOT_CHANGED };
  }
  if (response.status === 204) return { ok: true, value: true };
  return { ok: false, message: (await sentenceOf(response)) ?? NOT_CHANGED };
}

export function clearHabitProfile(): Promise<Outcome<{ total: number; message: string }>> {
  return send('POST', '/api/v1/habit-profile/clear', undefined, decodeHabitCleared);
}

/**
 * His choice on one nudge (T12). "Wait 30 minutes" is held by the server: the
 * order route refuses that card until heldUntil, so a screen need not trust
 * itself to keep the wait.
 */
export function chooseNudge(
  cardId: string,
  pattern: NudgePattern,
  action: NudgeActionName,
): Promise<Outcome<NudgeChoiceDone>> {
  return send(
    'POST',
    '/api/v1/nudges/choice',
    { card_id: cardId, pattern, action },
    decodeNudgeChoice,
  );
}

/** "Fewer tips like this" for one pattern, or back to every time. */
export function setNudgeFewer(
  pattern: NudgePattern,
  fewer: boolean,
): Promise<Outcome<{ fewer: boolean; message: string }>> {
  return send('PUT', `/api/v1/nudges/preferences/${id(pattern)}`, { fewer }, (answer) =>
    decodeNudgeFewer(answer, pattern),
  );
}

// --- the one order path -----------------------------------------------------

/**
 * Place the card he slid. The api runs the risk engine again and then the paper
 * venue; this sends the card id and nothing else, and returns only what came
 * back. A 2xx with `placed: false` is still a refusal, with the server's own
 * sentence, and is returned as one.
 */
export async function placeOrder(cardId: string): Promise<Outcome<PlacedView>> {
  const result = await send('POST', '/api/v1/orders', { card_id: cardId }, decodePlaced);
  if (!result.ok) return result;
  if (!result.value.placed) {
    return {
      ok: false,
      message: result.value.blockReason ?? result.value.message,
    };
  }
  return result;
}

/**
 * Build the card for a trade a strategy or rule is asking about, at the live
 * price now (`POST /v1/signals/{id}/card`). Building one saves a card, so this
 * is only ever called by his opening the page or asking for a fresh price. It
 * places nothing: the card goes through `placeOrder` like any other.
 */
export function openSignalCard(signalId: string): Promise<Outcome<PreviewResponse>> {
  return send('POST', `/api/v1/signals/${id(signalId)}/card`, {}, (a) =>
    // Our own route decoded the api's card already (`toPreview`).
    typeof a === 'object' && a !== null && 'maxLossPaise' in a && 'allowed' in a
      ? (a as PreviewResponse)
      : null,
  );
}

export type RunAction = 'pause' | 'resume' | 'switch-off';

/** Pause, resume or switch off one of his strategies or rules, by its run. */
export function switchRun(runId: string, action: RunAction): Promise<Outcome<RunSwitched>> {
  return send('POST', `/api/v1/runs/${id(runId)}/${action}`, {}, orNull(decodeRunSwitched));
}

/** Read the open positions back from the server. Null means it could not be read. */
export async function readPositions(): Promise<PositionRow[] | null> {
  try {
    const response = await fetch('/api/v1/positions', { cache: 'no-store' });
    if (!response.ok) return null;
    return decodePositionList(await response.json());
  } catch {
    return null;
  }
}

// --- STOP (S26, K5) ---------------------------------------------------------

/**
 * Halt everything. No body, no confirmation dialog, and no optimism: the
 * screen shows "paused" only on the receipt the server sent.
 *
 * `POST /v1/stop` is the one write the api accepts from a phone channel, which
 * is why it exists as its own path and takes nothing.
 */
export function stopEverything(): Promise<Outcome<StopReceipt>> {
  return send('POST', '/api/v1/stop', undefined, decodeStopReceipt);
}

/** Whether he is paused right now, and the receipt if he is. Null: unreadable. */
export async function readStopState(): Promise<StopState | null> {
  try {
    const response = await fetch('/api/v1/stop', { cache: 'no-store' });
    if (!response.ok) return null;
    return decodeStopState(await response.json());
  } catch {
    return null;
  }
}

/** Turn one strategy or agent back on, or lift his own pause with no owner. */
export function resumeStop(ownerId?: string): Promise<Outcome<Resumed>> {
  return send(
    'POST',
    '/api/v1/stop/resume',
    ownerId === undefined ? {} : { owner_id: ownerId },
    decodeResumed,
  );
}

/** Price the close. Closes nothing, and issues the token the confirm needs. */
export function previewCloseAll(): Promise<Outcome<ClosePreview>> {
  return send('POST', '/api/v1/stop/close-all/preview', undefined, decodeClosePreview);
}

/** Confirm against the figure he was shown. A token the server will not take closes nothing. */
export function closeAll(token: string): Promise<Outcome<CloseAllDone>> {
  return send('POST', '/api/v1/stop/close-all', { token }, decodeCloseAllDone);
}

// --- one position's exits (S25, O6) -----------------------------------------

/**
 * Price closing one trade. Closes nothing. A GET, so it goes through `read`
 * rather than `send`; the rule is the same: only what the server sent.
 */
export async function previewClose(symbol: string): Promise<Outcome<CloseOnePreview>> {
  let response: Response;
  try {
    response = await fetch(`/api/v1/positions/${id(symbol)}/close-preview`, { cache: 'no-store' });
  } catch {
    return { ok: false, message: NOT_CHANGED };
  }
  if (!response.ok) {
    return { ok: false, message: (await sentenceOf(response)) ?? NOT_CHANGED };
  }
  try {
    const value = decodeCloseOnePreview(await response.json());
    return value === null ? { ok: false, message: UNREADABLE } : { ok: true, value };
  } catch {
    return { ok: false, message: UNREADABLE };
  }
}

/** Close it: a reduce-only market order. Never refused for an old price (rule 11). */
export function closePosition(symbol: string): Promise<Outcome<ClosedOne>> {
  return send('POST', `/api/v1/positions/${id(symbol)}/close`, undefined, decodeClosedOne);
}

/**
 * Move the stop. The price is required: there is no way to remove a stop (rule 2).
 * It goes up in rupees a unit, as typed; the server turns it into the api's price.
 */
export function moveStop(symbol: string, stopRupees: string): Promise<Outcome<StopMovedView>> {
  return send(
    'POST',
    `/api/v1/positions/${id(symbol)}/stop`,
    { stop_rupees: stopRupees },
    decodeStopMoved,
  );
}

/**
 * What that stop would cost if it filled, priced by the api without moving
 * anything. Null when the api cannot say (or has no such route yet): the panel
 * then shows no figure, never a worked-out one.
 */
export async function previewStop(
  symbol: string,
  stopRupees: string,
): Promise<StopPreviewView | null> {
  try {
    const response = await fetch(
      `/api/v1/positions/${id(symbol)}/stop-preview?stop_rupees=${encodeURIComponent(stopRupees)}`,
      { cache: 'no-store' },
    );
    if (!response.ok) return null;
    return decodeStopPreview(await response.json());
  } catch {
    return null;
  }
}

/** Cancel an entry that has not filled. */
export function cancelEntry(orderId: string): Promise<Outcome<EntryCancelledView>> {
  return send('POST', `/api/v1/orders/${id(orderId)}/cancel`, undefined, decodeEntryCancelled);
}

// --- signing: a strategy, a rule, the agent's mandate (S19, S22) ------------

/** A throwing decoder as `send` wants it: null for a shape it does not know. */
function orNull<T>(decode: (answer: unknown) => T): (answer: unknown) => T | null {
  return (answer) => {
    try {
      return decode(answer);
    } catch {
      return null;
    }
  };
}

/** The rupees he typed, as the api's whole-rupee integers. */
export interface LimitsInput {
  budgetRupees: string;
  perTradeRupees?: string;
  dailyLossRupees?: string;
}

/**
 * Whole rupees from a text box, as the api's integer. An empty box is `null`,
 * which the api reads as "use the default"; the budget is required, so an
 * empty budget goes up as 0 and comes back as the server's "too low".
 */
export function rupeesOrNull(value: string | undefined): number | null {
  const digits = (value ?? '').replace(/[^0-9]/g, '');
  return digits === '' ? null : Number.parseInt(digits, 10);
}

export function limitsBody(input: LimitsInput): {
  budget_rupees: number;
  per_trade_rupees: number | null;
  daily_loss_rupees: number | null;
} {
  return {
    budget_rupees: rupeesOrNull(input.budgetRupees) ?? 0,
    per_trade_rupees: rupeesOrNull(input.perTradeRupees),
    daily_loss_rupees: rupeesOrNull(input.dailyLossRupees),
  };
}

/**
 * Switch a strategy (or one of his rules) on: the slide on S19.
 *
 * `POST <path>` with `confirm: true`. The api checks the gate, one owner per
 * market, the K1 ceilings and the K4 ladder again, signs the mandate and writes
 * the audit rows in one transaction. A run exists only if the answer carries
 * its id; anything else is not "switched on", whatever the message says.
 */
export function switchOnStrategy(
  path: string,
  input: LimitsInput & { approval: Approval; version?: number },
): Promise<Outcome<SwitchedOn>> {
  return send(
    'POST',
    path,
    {
      ...limitsBody(input),
      approval: input.approval,
      ...(input.version === undefined ? {} : { version: input.version }),
      confirm: true,
    },
    orNull(decodeSwitchedOn),
  );
}

/** The agent's choices, as the api's `MandateBody`. Confirm-each is the only value sent. */
export interface MandateInput extends LimitsInput {
  eventTypes: string[];
  instruments: string[];
}

function mandateBody(input: MandateInput, confirm: boolean) {
  return {
    event_types: input.eventTypes,
    instruments: input.instruments,
    ...limitsBody(input),
    // Q18 / D8: the only approval the agent has. The api refuses any other.
    approval: 'confirm_each',
    confirm,
  };
}

/** Price the mandate he has picked so far. Signs nothing. */
export function previewMandate(input: MandateInput): Promise<Outcome<MandatePreview>> {
  return send(
    'POST',
    '/api/v1/agent/mandate',
    mandateBody(input, false),
    orNull(decodeMandatePreview),
  );
}

/** Sign it: the slide on S22. Only a version the server made counts as signed. */
export function signMandate(input: MandateInput): Promise<Outcome<MandateSigned>> {
  return send(
    'POST',
    '/api/v1/agent/mandate',
    mandateBody(input, true),
    orNull(decodeMandateSigned),
  );
}

/**
 * Place the card the agent proposed, through the one order path. The same
 * `POST /v1/orders` the ticket uses, with the card id and nothing else; the
 * risk engine runs again before the paper venue.
 */
export function placeAgentProposal(cardId: string): Promise<Outcome<PlacedView>> {
  return placeOrder(cardId);
}
