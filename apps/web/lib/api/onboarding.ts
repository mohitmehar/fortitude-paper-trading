/**
 * The signed-out entry and onboarding calls (S01-S05), from the browser.
 *
 * Every path and request body is checked against the generated client
 * (`lib/api/schema.d.ts`): `Path` is `keyof paths`, and each body type is read
 * off that path's `requestBody`, so a route the api renames is a compile error
 * here and not a dead button. Responses are `dict[str, Any]` on the api side,
 * so they arrive as `unknown` and each is narrowed by a small decoder below -
 * a shape we cannot read is a failure, never a guess.
 *
 * All calls go to the app's own `/api/v1/...` proxy (`lib/server/upstream.ts`),
 * which carries the session cookie and adds the CSRF header for writes.
 */

import type { paths } from './schema';

type Path = keyof paths;
type Method = 'get' | 'post' | 'put';

/** The JSON body the generated client says `method path` takes. */
type BodyOf<P extends Path, M extends Method> = paths[P][M] extends {
  requestBody: { content: { 'application/json': infer B } };
}
  ? B
  : never;

export type Result<T> =
  { ok: true; value: T } | { ok: false; status: number; message: string; code?: string };

/** What a trader reads when the api says the mobile number belongs to someone else's record. */
export const CONTACT_IN_USE_SENTENCE =
  'That mobile number is already used with another account. Please give me a different one.';

/** The api's `error.code` for a failed answer, when it sent one. */
async function errorCode(response: Response): Promise<string | undefined> {
  try {
    const body: unknown = await response.clone().json();
    const error = (body as { error?: { code?: unknown } } | null)?.error;
    return typeof error?.code === 'string' ? error.code : undefined;
  } catch {
    return undefined;
  }
}

const DEFAULT_FAIL = 'That did not go through. Try again.';

async function sentence(response: Response): Promise<string | undefined> {
  try {
    const body: unknown = await response.json();
    if (typeof body !== 'object' || body === null) return undefined;
    const record = body as Record<string, unknown>;
    if (typeof record.detail === 'string' && record.detail !== '') return record.detail;
    const error = record.error;
    if (typeof error === 'object' && error !== null) {
      const message = (error as Record<string, unknown>).message;
      if (typeof message === 'string' && message !== '') return message;
    }
  } catch {
    // No sentence; the plain one is used.
  }
  return undefined;
}

async function call<T>(
  method: 'GET' | 'POST' | 'PUT',
  path: Path,
  body: unknown,
  read: (value: unknown) => T | null,
): Promise<Result<T>> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers: body === undefined ? undefined : { 'content-type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: 'no-store',
    });
  } catch {
    return { ok: false, status: 0, message: 'The service could not be reached. Try again.' };
  }
  if (!response.ok) {
    const code = await errorCode(response);
    if (code === 'contact_in_use') {
      return { ok: false, status: response.status, message: CONTACT_IN_USE_SENTENCE, code };
    }
    return {
      ok: false,
      status: response.status,
      message: (await sentence(response)) ?? DEFAULT_FAIL,
      ...(code === undefined ? {} : { code }),
    };
  }
  let value: unknown = null;
  if (response.status !== 204) {
    try {
      value = await response.json();
    } catch {
      value = null;
    }
  }
  const decoded = read(value);
  if (decoded === null) {
    return {
      ok: false,
      status: response.status,
      message: 'The answer could not be read. Try again.',
    };
  }
  return { ok: true, value: decoded };
}

// --- decoders ---------------------------------------------------------------

function record(value: unknown): Record<string, unknown> | null {
  return typeof value === 'object' && value !== null ? (value as Record<string, unknown>) : null;
}

function str(value: unknown): string | null {
  return typeof value === 'string' ? value : null;
}

function message(value: unknown): { message: string } | null {
  const m = str(record(value)?.message);
  return m === null ? null : { message: m };
}

export type NextStep = 'notice' | 'terms' | 'decide' | 'done';

function nextStep(value: unknown): NextStep | null {
  return value === 'notice' || value === 'terms' || value === 'decide' || value === 'done'
    ? value
    : null;
}

export interface Me {
  email: string;
  nextStep: NextStep;
}

function decodeMe(value: unknown): Me | null {
  const r = record(value);
  const step = nextStep(r?.next_step);
  const email = str(r?.email) ?? '';
  return step === null ? null : { email, nextStep: step };
}

export interface Terms {
  version: string;
  paragraphs: string[];
}

function decodeTerms(value: unknown): Terms | null {
  const r = record(value);
  const version = str(r?.version);
  const paragraphs = r?.paragraphs;
  if (version === null || !Array.isArray(paragraphs)) return null;
  if (!paragraphs.every((p) => typeof p === 'string')) return null;
  return { version, paragraphs: paragraphs as string[] };
}

export interface Notice {
  notice: string;
  realMoney: string;
  /**
   * True when the api takes the shared beta passcode in place of an emailed
   * code (beta only, off by default). Only the flag: the passcode never
   * leaves the api. Anything but a literal `true` reads as off.
   */
  betaPasscode: boolean;
}

function decodeNotice(value: unknown): Notice | null {
  const r = record(value);
  const notice = str(r?.notice);
  const realMoney = str(r?.real_money);
  return notice === null || realMoney === null
    ? null
    : { notice, realMoney, betaPasscode: r?.beta_passcode === true };
}

export interface DecideCopy {
  reassurance: string;
  answers: string[];
}

function decodeDecide(value: unknown): DecideCopy | null {
  const r = record(value);
  const reassurance = str(r?.reassurance);
  const answers = r?.answers;
  if (reassurance === null || !Array.isArray(answers)) return null;
  if (!answers.every((a) => typeof a === 'string')) return null;
  return { reassurance, answers: answers as string[] };
}

export interface PaperAccount {
  startingPaise: number;
  /** What one trade may lose by default on this account, from the api's config. */
  defaultRiskPaise: number;
}

function int(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) ? value : null;
}

function decodePaperAccount(value: unknown): PaperAccount | null {
  const r = record(value);
  const start = int(r?.starting_paise);
  const risk = int(r?.default_risk_paise);
  return start === null || risk === null ? null : { startingPaise: start, defaultRiskPaise: risk };
}

/** A reset that ran answers `needs_confirm: false` with the new figures. */
function decodeResetDone(value: unknown): PaperAccount | null {
  if (record(value)?.needs_confirm !== false) return null;
  return decodePaperAccount(value);
}

export interface PushConfig {
  /** False while the server has no VAPID key: alerts cannot be turned on yet. */
  ready: boolean;
  vapidPublicKey: string;
  platform: 'ios' | 'android' | 'desktop';
  pushPossible: boolean;
  needsInstall: boolean;
  /** The api's own sentence for this device, when it has one. */
  message: string | null;
}

function decodePushConfig(value: unknown): PushConfig | null {
  const r = record(value);
  const platform = r?.platform;
  if (platform !== 'ios' && platform !== 'android' && platform !== 'desktop') return null;
  if (typeof r?.push_possible !== 'boolean') return null;
  return {
    ready: r.ready === true,
    vapidPublicKey: str(r.vapid_public_key) ?? '',
    platform,
    pushPossible: r.push_possible,
    needsInstall: r.needs_install === true,
    message: str(r.message),
  };
}

export interface InviteView {
  email: string | null;
}

function decodeInvite(value: unknown): InviteView | null {
  const r = record(value);
  return r === null ? null : { email: str(r.email) };
}

const nothing = (): true => true;

// --- calls ------------------------------------------------------------------

export function getMe(): Promise<Result<Me>> {
  return call('GET', '/v1/me', undefined, decodeMe);
}

/**
 * The api's answer to a request. `approved` is true in the open beta (ADR 0011):
 * he is in already and signs in with the shared beta code. Anything but a literal
 * `true` reads as "on the list", the old answer.
 */
export interface AccessAnswer {
  message: string;
  approved: boolean;
}

export function decodeAccessAnswer(value: unknown): AccessAnswer | null {
  const m = message(value);
  return m === null ? null : { message: m.message, approved: record(value)?.approved === true };
}

export function requestAccess(
  body: BodyOf<'/v1/access-requests', 'post'>,
): Promise<Result<AccessAnswer>> {
  return call('POST', '/v1/access-requests', body, decodeAccessAnswer);
}

export function openInvite(invite: string): Promise<Result<InviteView>> {
  const body: BodyOf<'/v1/auth/invite/open', 'post'> = { invite };
  return call('POST', '/v1/auth/invite/open', body, decodeInvite);
}

/** Email only: there is no SMS provider, and the api refuses the phone channel. */
export function redeemInvite(invite: string): Promise<Result<{ message: string }>> {
  const body: BodyOf<'/v1/auth/invite/redeem', 'post'> = { invite, channel: 'email' };
  return call('POST', '/v1/auth/invite/redeem', body, message);
}

/** Email only, for the same reason. */
export function sendCode(email: string): Promise<Result<{ message: string }>> {
  const body: BodyOf<'/v1/auth/otp/send', 'post'> = { identifier: email, channel: 'email' };
  return call('POST', '/v1/auth/otp/send', body, message);
}

/** `code` is the 6-digit emailed code, or the beta passcode when that is on. */
export function verifyCode(email: string, code: string): Promise<Result<NextStep>> {
  const body: BodyOf<'/v1/auth/otp/verify', 'post'> = { identifier: email, code };
  return call('POST', '/v1/auth/otp/verify', body, (v) => nextStep(record(v)?.next_step));
}

export function getNotice(): Promise<Result<Notice>> {
  return call('GET', '/v1/copy/notice', undefined, decodeNotice);
}

export function markNoticeViewed(): Promise<Result<true>> {
  return call('POST', '/v1/me/notice-viewed', undefined, nothing);
}

export function getTerms(): Promise<Result<Terms>> {
  return call('GET', '/v1/terms', undefined, decodeTerms);
}

export function acceptTerms(version: string): Promise<Result<NextStep>> {
  const body: BodyOf<'/v1/consents', 'post'> = { kind: 'terms', version, accepted: true };
  return call('POST', '/v1/consents', body, (v) => nextStep(record(v)?.next_step));
}

export function getDecideCopy(): Promise<Result<DecideCopy>> {
  return call('GET', '/v1/copy/decide', undefined, decodeDecide);
}

export function answerDecide(decide: string): Promise<Result<true>> {
  const body: BodyOf<'/v1/me/preferences', 'put'> = { decide };
  return call('PUT', '/v1/me/preferences', body, (v) => (record(v) === null ? null : true));
}

export function getPaperAccount(): Promise<Result<PaperAccount>> {
  return call('GET', '/v1/paper-account', undefined, decodePaperAccount);
}

/**
 * The starting amount he picked (S05). Only called when it differs from the
 * account the api opened, and only before his first trade: with nothing open
 * the api's reset needs one confirm, which this is. Refusals (a stale price, a
 * pause, an amount out of range) come back as the api's own sentence.
 */
export function setStartingAmount(amountRupees: number): Promise<Result<PaperAccount>> {
  const body: BodyOf<'/v1/paper-account/reset', 'post'> = {
    amount_rupees: amountRupees,
    confirm: true,
    confirm_positions: false,
  };
  return call('POST', '/v1/paper-account/reset', body, decodeResetDone);
}

export function getPushConfig(): Promise<Result<PushConfig>> {
  return call('GET', '/v1/push/config', undefined, decodePushConfig);
}

export function recordPushPermission(
  state: BodyOf<'/v1/push/permission', 'post'>['state'],
): Promise<Result<true>> {
  const body: BodyOf<'/v1/push/permission', 'post'> = { state };
  return call('POST', '/v1/push/permission', body, nothing);
}

export function subscribePush(
  body: BodyOf<'/v1/push/subscriptions', 'post'>,
): Promise<Result<true>> {
  return call('POST', '/v1/push/subscriptions', body, nothing);
}

/** "Can I use real money?", answered by the api in one fixed sentence. */
export function getRealMoney(): Promise<Result<{ message: string }>> {
  return call('GET', '/v1/real-money', undefined, message);
}

/** The PRD's labels for the five answers (S04). The api holds the codes. */
export const DECIDE_LABELS: Readonly<Record<string, string>> = {
  charts: 'Charts',
  news: 'News',
  research: 'Analyst research',
  link: 'A link or screenshot',
  strategy: 'Let a strategy do it',
};
