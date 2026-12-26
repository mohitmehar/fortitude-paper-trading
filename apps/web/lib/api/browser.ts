/**
 * What the **browser** calls, from a client component.
 *
 * Separate from `lib/api/server.ts`, which a server component uses: that one
 * reads `next/headers` to carry the session cookie and cannot be imported into
 * a bundle. These go to the app's own origin, so the cookie rides along by
 * itself.
 *
 * Nothing here computes anything: it sends what the trader did and returns what
 * the server said.
 *
 * Most of these are the **six endpoints Module 4 owns** - candles, indicators,
 * the card preview, the leverage context, nudges and market context. Those have
 * no api behind them at all, in this build or any yet: they are served from
 * `app/api/v1/<name>` over the fixtures in `lib/fixtures/`, and
 * `docs/schema-requests/module-4.md` section 3 is the request for them. They
 * are the fixture path the brief says to keep.
 *
 * `fetchReadback` is the exception and is not a fixture any more. See its own
 * note.
 */

import type {
  CandlesResponse,
  IndicatorsResponse,
  LeverageContextResponse,
  LeverageVariant,
  LivePriceResponse,
  MarketContextResponse,
  NudgesResponse,
  PreviewDraft,
  PreviewResponse,
  SizedDraft,
  SizedResponse,
  Resolution,
  Side,
} from '../contracts';
import type { Approval, SwitchOnPreview } from '../wire/marketplace';
import { decodeSwitchOnPreview } from './decode/marketplace';
import { decodeStopOdds, type StopOdds } from './decode/stop-odds';
import { API_SYMBOL } from './symbols';
import { decodeKisaAnswer } from './decode/kisa';
import { decodeChatIntent } from './decode/chat';
import type { ChatIntent } from '../wire/chat';
import { glossaryAnswer } from '../glossary';
import { decodeShellAccount, type ShellAccount } from './decode/trade';
import { decodeNews, type NewsResponse } from './decode/news';
import type { KisaAnswer } from '../wire/kisa';
import {
  decodeBacktestRequested,
  decodeReadback,
  decodeRunSwitched,
  decodeSavedRule,
} from './decode/rules';
import type {
  AmberChoice,
  BacktestRequested,
  ReadbackResponse,
  RunSwitched,
  SavedRule,
} from '../wire/rules';

/**
 * A failed call, with the status and the server's own sentence kept.
 *
 * The status is the point. A screen that turns every failure into "something
 * went wrong" cannot tell a trader the one thing worth knowing - that a 503 is
 * the server saying a part of it is not wired, and retrying will not help.
 */
export class BrowserApiError extends Error {
  constructor(
    readonly status: number,
    readonly path: string,
    readonly detail: string | undefined,
  ) {
    super(`${path} answered ${status}`);
    this.name = 'BrowserApiError';
  }

  get unavailable(): boolean {
    return this.status === 503;
  }
}

async function detailOf(response: Response): Promise<string | undefined> {
  try {
    const body: unknown = await response.json();
    if (typeof body === 'object' && body !== null && 'detail' in body) {
      const detail = (body as { detail: unknown }).detail;
      if (typeof detail === 'string') return detail;
    }
  } catch {
    // Not JSON. The status is all we have, and it is enough.
  }
  return undefined;
}

async function get<T>(path: string, params: Record<string, string | undefined>): Promise<T> {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined) search.set(key, value);
  }
  const response = await fetch(`${path}?${search.toString()}`, { cache: 'no-store' });
  if (!response.ok) throw new BrowserApiError(response.status, path, await detailOf(response));
  return (await response.json()) as T;
}

async function post<T>(path: string, body: unknown): Promise<T> {
  const response = await fetch(path, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body),
    cache: 'no-store',
  });
  if (!response.ok) throw new BrowserApiError(response.status, path, await detailOf(response));
  return (await response.json()) as T;
}

export function fetchCandles(symbol: string, resolution: Resolution): Promise<CandlesResponse> {
  return get<CandlesResponse>('/api/v1/candles', { symbol, resolution });
}

/** The latest price for one instrument, for the chart's live right edge. */
export function fetchLivePrice(symbol: string): Promise<LivePriceResponse> {
  return get<LivePriceResponse>('/api/v1/live-price', { symbol });
}

export function fetchIndicators(
  symbol: string,
  resolution: Resolution,
  names: readonly string[],
): Promise<IndicatorsResponse> {
  return get<IndicatorsResponse>('/api/v1/indicators', {
    symbol,
    resolution,
    names: names.join(','),
  });
}

/** A dollar price as rupees a unit (integer paise), at the api's own rate. Null if it cannot be priced. */
export async function fetchRupeePrice(instrument: string, price: string): Promise<string | null> {
  try {
    const body = await get<{ paise?: unknown }>('/api/v1/rupee-price', {
      symbol: instrument,
      price,
    });
    return typeof body.paise === 'string' && /^-?\d+$/.test(body.paise) ? body.paise : null;
  } catch {
    return null;
  }
}

export function fetchPreview(draft: PreviewDraft): Promise<PreviewResponse> {
  return post<PreviewResponse>('/api/v1/cards/preview', draft);
}

/** Option A: the card from capital and leverage, the stop from his limits. */
export function fetchSized(draft: SizedDraft): Promise<SizedResponse> {
  return post<SizedResponse>('/api/v1/cards/sized', draft);
}

export function fetchLeverageContext(options: {
  instrument: string;
  side: Side;
  stop: string;
  entry?: string;
  capitalPaise?: string;
  maxLossPaise?: string;
  variant?: LeverageVariant;
  /** Which levels are allowed depends on the mode: a cross forced close sits further away. */
  marginMode?: 'isolated' | 'cross';
}): Promise<LeverageContextResponse> {
  return get<LeverageContextResponse>('/api/v1/leverage/context', {
    instrument: options.instrument,
    side: options.side,
    stop: options.stop,
    entry: options.entry,
    capital: options.capitalPaise,
    max_loss: options.maxLossPaise,
    variant: options.variant,
    margin_mode: options.marginMode,
  });
}

export function fetchNudges(body: {
  instrument: string;
  side: Side;
  maxLossPaise: string;
  source?: 'manual' | 'chart';
  context?: Record<string, unknown>;
}): Promise<NudgesResponse> {
  return post<NudgesResponse>('/api/v1/nudges', body);
}

export function fetchMarketContext(instrument: string): Promise<MarketContextResponse> {
  return get<MarketContextResponse>('/api/v1/market-context', { instrument });
}

/** S16's headlines (`GET /v1/news`), through the same-origin proxy. */
export async function fetchNews(): Promise<NewsResponse> {
  return decodeNews(await get<unknown>('/api/v1/news', {}));
}

// ---------------------------------------------------------------------------
// S17-S34. Same rule: the screen sends what he did and renders what came back.
// Each route is filed in docs/schema-requests/module-4.md.
// ---------------------------------------------------------------------------

/**
 * Re-price the switch-on form (S19). The limits travel as **rupees he typed**
 * and come back as integer paise with their K1 ceilings, so no browser
 * multiplies a budget by a percentage.
 */
export async function fetchSwitchOnPreview(
  slug: string,
  body: SwitchOnFields,
): Promise<SwitchOnPreview> {
  return fetchSwitchOnPreviewAt(switchOnPath(slug), body);
}

/** Where a strategy re-prices. One of his own rules uses `rulesSwitchOnPath`. */
export function switchOnPath(slug: string): string {
  return `/api/v1/strategies/${encodeURIComponent(slug)}/switch-on`;
}

/** Where one of his own rules re-prices (spec 08, P3). */
export function rulesSwitchOnPath(ruleId: string): string {
  return `/api/v1/rules/${encodeURIComponent(ruleId)}/switch-on`;
}

/**
 * Re-price the switch-on form at whichever route owns it.
 *
 * A marketplace strategy and one of his own rules answer the same shape from
 * two routes, so the form is told its path rather than guessing from the id.
 */
export async function fetchSwitchOnPreviewAt(
  path: string,
  body: SwitchOnFields,
): Promise<SwitchOnPreview> {
  // The api's `SwitchOnBody` is strict: snake_case, whole rupees as integers.
  // An empty box is null (the server's default); the budget is required, so an
  // empty one goes up as 0 and comes back as the server's "too low".
  const whole = (value: string | undefined): number | null => {
    const digits = (value ?? '').replace(/[^0-9]/g, '');
    return digits === '' ? null : Number.parseInt(digits, 10);
  };
  return decodeSwitchOnPreview(
    await post<unknown>(path, {
      budget_rupees: whole(body.budgetRupees) ?? 0,
      per_trade_rupees: whole(body.perTradeRupees),
      daily_loss_rupees: whole(body.dailyLossRupees),
      approval: body.approval ?? 'confirm_each',
    }),
  );
}

/** What he typed on the switch-on form: whole rupees, as typed. */
export interface SwitchOnFields {
  budgetRupees?: string;
  perTradeRupees?: string;
  dailyLossRupees?: string;
  approval?: Approval;
}

function rulePath(ruleId: string, action: string): string {
  return `/api/v1/rules/${encodeURIComponent(ruleId)}/${action}`;
}

/**
 * Ask the worker to backtest one version (`POST /v1/rules/{id}/backtest`).
 * Nothing is computed here or by the api; the answer says whether it was
 * queued or was already asked for today.
 */
export async function requestRuleBacktest(
  ruleId: string,
  version?: number,
): Promise<BacktestRequested> {
  return decodeBacktestRequested(
    await post<unknown>(rulePath(ruleId, 'backtest'), version === undefined ? {} : { version }),
  );
}

/** Stop new entries from this rule. Its stops and open trades stay. */
export async function pauseRule(ruleId: string): Promise<RunSwitched> {
  return decodeRunSwitched(await post<unknown>(rulePath(ruleId, 'pause'), {}));
}

/** Let a paused rule take new entries again, in the mode he chose for it. */
export async function resumeRule(ruleId: string): Promise<RunSwitched> {
  return decodeRunSwitched(await post<unknown>(rulePath(ruleId, 'resume'), {}));
}

/**
 * An edit of one of his rules, as the next version (`POST /v1/rules/{id}/versions`).
 *
 * The same body as the first save - his words and what he settled - because
 * the server re-reads his words rather than trusting a parse (rule 3). An
 * identical rule answers `no_change` and makes no version.
 */
export async function saveRuleVersion(
  ruleId: string,
  text: string,
  choices: readonly AmberChoice[],
  options: { acknowledged?: boolean } = {},
): Promise<SavedRule> {
  return decodeSavedRule(
    await post<unknown>(rulePath(ruleId, 'versions'), saveBody(text, choices, options)),
  );
}

function saveBody(
  text: string,
  choices: readonly AmberChoice[],
  options: { acknowledged?: boolean },
): Record<string, unknown> {
  return {
    text,
    acknowledged: options.acknowledged ?? false,
    confirm: choices.map((c) => ({
      case_id: c.caseId,
      field: c.field,
      ...(c.value === undefined ? {} : { value: c.value }),
    })),
  };
}

/**
 * Read a typed rule back (S20). His words go up; a read-back built by code
 * comes down. Nothing the model wrote is ever sent back up (rule 3).
 *
 * **This one answers 503 in this build, and that is the correct answer.**
 * Reading a plain-words rule is a model call, and the api holds no model key:
 * `rules_port.UnavailableRules` raises 503 with `copy.RULES_UNAVAILABLE`, the
 * same arrangement as `UnavailableSms`. The fixture that used to stand in here
 * has been deleted. A screen showing a made-up read-back of a real rule is the
 * worst failure on this list - he would confirm a rule nothing parsed - so the
 * composer shows the refusal and offers no confirm control at all.
 */
export async function fetchReadback(text: string): Promise<ReadbackResponse> {
  return decodeReadback(await post<unknown>('/api/v1/rules/readback', { text }));
}

/**
 * Ask Kisa one question (`POST /v1/kisa/ask`, `kisa_answer.v1`).
 *
 * Each question stands alone: no earlier answer travels back up, because
 * nothing the model wrote may be fed into a later prompt (rule 3). Kisa reads
 * only. A 503 means the model is not reachable right now and a 429 that he
 * asked a lot this hour; `BrowserApiError` keeps the server's sentence for both.
 */
export async function askKisa(question: string, previousQuestion?: string): Promise<KisaAnswer> {
  // A plain "what is a stop?" is answered from fixed words, here and now, so a
  // beginner is never left with "can't answer right now" on the app's own chips.
  const fixed = glossaryAnswer(question);
  if (fixed !== null) return fixed;
  // His own last question only, so "and silver?" can be read. Never Kisa's
  // answer: nothing the model wrote goes back up (rule 3).
  const body =
    previousQuestion === undefined
      ? { question }
      : { question, previous_question: previousQuestion.slice(0, 500) };
  return decodeKisaAnswer(await post<unknown>('/api/v1/kisa/ask', body));
}

/**
 * What one Chat trade message is (`POST /v1/kisa/intent`): a trade, a limit, a
 * rule, a backtest or a question. A label, checked by the api against his own
 * words; it builds nothing. The card that may follow comes from the engine's
 * preview, exactly as on the ticket, and only his slide places it.
 *
 * `previousText` is his own last message, never anything Kisa said (rule 3).
 * `screenInstrument` is the market on the screen he typed from.
 */
export async function readIntent(
  text: string,
  options: { previousText?: string; screenInstrument?: string } = {},
): Promise<ChatIntent> {
  const body: Record<string, unknown> = { text: text.slice(0, 500) };
  if (options.previousText !== undefined) body.previous_text = options.previousText.slice(0, 500);
  if (options.screenInstrument !== undefined) {
    body.screen = { instrument: options.screenInstrument };
  }
  return decodeChatIntent(await post<unknown>('/api/v1/kisa/intent', body));
}

/**
 * The paper wallet, read again from the browser (`GET /v1/account`), so the
 * header's "Free X of Y" follows a trade without a full page load. Null when
 * the body cannot be read; a failed call throws `BrowserApiError`.
 */
export async function fetchAccount(): Promise<ShellAccount | null> {
  return decodeShellAccount(await get<unknown>('/api/v1/account', {}));
}

/**
 * Save what he confirmed on the card as version 1 of a rule of his own (S20).
 *
 * **His words go up again, not the read-back.** The server re-reads them and
 * applies the amber values he settled by code, so nothing the model wrote
 * travels back into a prompt (rule 3), and a re-read that parses differently
 * refuses rather than saving a rule he did not see.
 *
 * `choices` are the two halves of each confirmed line's `valueRef`. The screen
 * splits the ref and sends nothing else: which field a ref names is the
 * server's business, not a browser's.
 */
export async function saveRule(
  text: string,
  choices: readonly AmberChoice[],
  options: { acknowledged?: boolean } = {},
): Promise<SavedRule> {
  return decodeSavedRule(await post<unknown>('/api/v1/rules', saveBody(text, choices, options)));
}

/**
 * A line's `valueRef` as the two halves the save takes.
 *
 * `compile_readback` writes `<case_id>.<field>`, and a case id has no dot in
 * it, so the first dot is the split. A ref without one is sent as it stands and
 * the server refuses it in plain words, rather than this guessing.
 */
export function amberChoice(valueRef: string): AmberChoice {
  const cut = valueRef.indexOf('.');
  return cut === -1
    ? { caseId: valueRef, field: valueRef }
    : { caseId: valueRef.slice(0, cut), field: valueRef.slice(cut + 1) };
}

/**
 * How often a stop this far away was reached over the last `windowDays` days.
 *
 * Never throws and never invents: a 404, a 5xx, a dropped connection or an
 * answer that does not decode all come back as "unknown", and the ladder then
 * draws no red bar. There is deliberately no fixture behind this call.
 *
 * The api's query is `stop_pct` and `days` (`get_stop_odds` in
 * `routes_trade.py`), and its answer carries both sides' counts; the side picks
 * one.
 */
export async function fetchStopOdds(
  instrument: string,
  options: { side: Side; stopDistancePct: string; windowDays: number },
): Promise<StopOdds> {
  const symbol = API_SYMBOL[instrument];
  if (symbol === undefined) return { kind: 'unknown', reason: 'unavailable' };
  try {
    const body = await get<unknown>(`/api/v1/instruments/${encodeURIComponent(symbol)}/stop-odds`, {
      stop_pct: options.stopDistancePct,
      days: String(options.windowDays),
    });
    return decodeStopOdds(body, options.side);
  } catch {
    return { kind: 'unknown', reason: 'unavailable' };
  }
}

// ---------------------------------------------------------------------------
// Nudge choices (T12). The server records what he chose, so "Wait 30 minutes"
// is enforced by the order route, not by this page.
// ---------------------------------------------------------------------------

export interface NudgeChoiceResult {
  action: 'go_ahead' | 'wait_30' | 'cancel';
  /** ISO time the card is held until, for wait_30. */
  held_until?: string | null;
  message?: string | null;
}

export function sendNudgeChoice(choice: {
  cardId: string;
  pattern: string;
  action: 'go_ahead' | 'wait_30' | 'cancel';
}): Promise<NudgeChoiceResult> {
  return post<NudgeChoiceResult>('/api/v1/nudges/choice', {
    card_id: choice.cardId,
    pattern: choice.pattern,
    action: choice.action,
  });
}

export async function fewerNudges(pattern: string): Promise<void> {
  const path = `/api/v1/nudges/preferences/${encodeURIComponent(pattern)}`;
  const response = await fetch(path, {
    method: 'PUT',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ fewer: true }),
    cache: 'no-store',
  });
  if (!response.ok) throw new BrowserApiError(response.status, path, await detailOf(response));
}
