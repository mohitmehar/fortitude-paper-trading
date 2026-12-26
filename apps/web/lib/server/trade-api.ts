/**
 * The module-4 routes, answered by the api. **Server only.**
 *
 * The browser still asks `/api/v1/candles`, `/cards/preview`,
 * `/leverage/context` and `/market-context` in the shapes `lib/contracts.ts`
 * describes; each handler now translates that into the api's own trade routes
 * (`routes_trade.py`) and translates the answer back. The translation is the
 * only thing this file does: it sizes nothing, risk-checks nothing and
 * multiplies no rupee figure. Every rupee figure on a card is the engine's.
 *
 * Fails closed throughout. An answer that does not decode is a 502 with a
 * sentence, and the screen shows "could not be priced" - never a number.
 */

import type {
  CandlesResponse,
  LeverageContextResponse,
  LeverageLevel,
  LivePriceResponse,
  MarketContextResponse,
  PreviewDraft,
  PreviewResponse,
  Resolution,
  Side,
  SizedDraft,
  SizedResponse,
} from '../contracts';
import { TARGET_MULTIPLES } from '../contracts';
import { decodeSizedExtras } from '../api/decode/sized';
import {
  decodeCandles,
  decodeCard,
  decodeInstruments,
  decodePaperAccountLite,
  isDecimal,
  sideToApi,
  type CardView,
  type InstrumentRow,
} from '../api/decode/trade';
import { API_SYMBOL } from '../api/symbols';
import {
  LOOKAHEAD_DAYS,
  calendarNoteFrom,
  decodeCalendar,
  nextEventFrom,
  usMarketFrom,
} from '../calendar';
import { findInstrument } from '../instruments';
import { clampRiskPaise, perTradeLimitFromBody } from '../risk-default';
import { callApi, type Upstream } from './upstream';
import {
  averageTrueRange,
  moveBps,
  priceToPaise,
  roundDiv,
  rupeeTicks,
  rupeesToPrice,
  scalePrice,
  snapToTick,
  unscalePrice,
} from './prices';

export type Failure = { failure: Upstream };

export function isFailure<T>(value: T | Failure): value is Failure {
  return typeof value === 'object' && value !== null && 'failure' in value;
}

function fail(status: number, detail: string): Failure {
  return { failure: { status, body: { detail }, setCookies: [] } };
}

const UNREADABLE = 'The service sent something this app could not read. Nothing is shown.';

/** Pass an api refusal through with its own status and sentence. */
function refused(result: Upstream): Failure {
  return { failure: result };
}

export async function loadInstruments(request: Request): Promise<InstrumentRow[] | Failure> {
  const result = await callApi(request, 'GET', '/v1/instruments');
  if (result.status !== 200) return refused(result);
  return decodeInstruments(result.body) ?? fail(502, UNREADABLE);
}

/**
 * One upstream read (`GET /v1/instruments`), so the chart can poll the price
 * without re-reading its bars, the account and the limits every few seconds.
 */
export async function livePriceResponse(
  request: Request,
  instrumentId: string,
): Promise<LivePriceResponse | Failure> {
  const symbol = API_SYMBOL[instrumentId];
  if (symbol === undefined) return fail(404, 'Unknown instrument.');
  const instruments = await loadInstruments(request);
  if (isFailure(instruments)) return instruments;
  const row = instruments.find((i) => i.symbol === symbol);
  if (row === undefined || row.mark === null || row.markAgeSeconds === null) {
    return fail(503, 'There is no live price for this right now.');
  }
  return {
    symbol: instrumentId,
    markPrice: row.mark,
    markPaise: row.markPaise ?? undefined,
    priceAgeMs: row.markAgeSeconds * 1000,
    marketOpen: row.marketOpen,
  };
}

/** How far back each timeframe reads. Shared with the indicators route, so both read the same bars. */
export const RANGE_FOR: Record<Resolution, string> = {
  '1m': '1d',
  '5m': '5d',
  '15m': '5d',
  '1h': '1mo',
  '4h': '3mo',
  '1d': '1y',
};

// ---------------------------------------------------------------------------
// Candles
// ---------------------------------------------------------------------------

export async function candlesResponse(
  request: Request,
  instrumentId: string,
  resolution: Resolution,
): Promise<CandlesResponse | Failure> {
  const symbol = API_SYMBOL[instrumentId];
  const spec = findInstrument(instrumentId);
  if (symbol === undefined || spec === undefined) return fail(404, 'Unknown instrument.');

  const [instruments, bars, daily, account, limits] = await Promise.all([
    loadInstruments(request),
    callApi(request, 'GET', `/v1/instruments/${symbol}/candles`, {
      query: new URLSearchParams({ interval: resolution, range: RANGE_FOR[resolution] }),
    }),
    callApi(request, 'GET', `/v1/instruments/${symbol}/candles`, {
      query: new URLSearchParams({ interval: '1d', range: '3mo' }),
    }),
    callApi(request, 'GET', '/v1/paper-account'),
    callApi(request, 'GET', '/v1/limits'),
  ]);
  if (isFailure(instruments)) return instruments;
  if (bars.status !== 200) return refused(bars);
  if (account.status !== 200) return refused(account);

  const row = instruments.find((i) => i.symbol === symbol);
  if (row === undefined || row.mark === null || row.markAgeSeconds === null) {
    return fail(503, 'There is no live price for this right now.');
  }
  const rows = decodeCandles(bars.body);
  const acct = decodePaperAccountLite(account.body);
  if (rows === null || acct === null) return fail(502, UNREADABLE);
  if (rows.length === 0) return fail(404, 'No prices for that timeframe.');

  // Where Buy and Sell put the three lines: the live price, a stop a day's
  // typical move away, and a target at twice that.
  const dailyRows = daily.status === 200 ? decodeCandles(daily.body) : null;
  const tick = scalePrice(row.tickSize);
  const entry = scalePrice(row.mark);
  const typical =
    dailyRows === null
      ? null
      : averageTrueRange(
          dailyRows.flatMap((d) => {
            const high = scalePrice(d.high);
            const low = scalePrice(d.low);
            const close = scalePrice(d.close);
            return high === null || low === null || close === null ? [] : [{ high, low, close }];
          }),
        );
  if (tick === null || entry === null || typical === null) {
    return fail(503, 'There is not enough price history to place the lines yet.');
  }
  const lines = (side: Side): { entry: string; stop: string; target: string } => {
    const away = side === 'buy' ? -typical : typical;
    return {
      entry: unscalePrice(snapToTick(entry, tick)),
      stop: unscalePrice(snapToTick(entry + away, tick)),
      target: unscalePrice(snapToTick(entry - away * 2n, tick)),
    };
  };

  // The rupee price scale: round-rupee labels over everything the chart can
  // show (the bars and all six lines), placed at the dollar price the api's rate
  // gives each. The browser draws them where they were put.
  let lo = entry;
  let hi = entry;
  for (const text of [
    ...rows.flatMap((r) => [r.low, r.high]),
    ...Object.values(lines('buy')),
    ...Object.values(lines('sell')),
  ]) {
    const value = scalePrice(text);
    if (value === null) continue;
    if (value < lo) lo = value;
    if (value > hi) hi = value;
  }
  const pad = (hi - lo) / 10n;
  const ticks =
    row.markPaise === null
      ? []
      : rupeeTicks(
          unscalePrice(lo > pad ? lo - pad : lo),
          unscalePrice(hi + pad),
          row.mark,
          row.markPaise,
          row.tickSize,
        );

  return {
    symbol: instrumentId,
    resolution,
    candles: rows.map((r) => ({
      time: r.time,
      open: Number(r.open),
      high: Number(r.high),
      low: Number(r.low),
      close: Number(r.close),
    })),
    // His own fills and scheduled events are not served by the api yet.
    markers: [],
    markPrice: row.mark,
    markPaise: row.markPaise ?? undefined,
    rupeeTicks: ticks.length === 0 ? undefined : ticks,
    tickSize: row.tickSize,
    priceAgeMs: row.markAgeSeconds * 1000,
    feed: 'primary',
    marketOpen: row.marketOpen,
    shutNote: row.marketOpen ? undefined : (row.shutNote ?? undefined),
    defaults: { buy: lines('buy'), sell: lines('sell') },
    // The normal daily wiggle: the same typical move the default stop uses,
    // as a price distance and as rupees a unit at the api's rate.
    typicalMove: unscalePrice(typical),
    typicalMovePaise:
      row.markPaise === null
        ? undefined
        : (priceToPaise(unscalePrice(typical), row.mark, row.markPaise) ?? undefined),
    // Never above his own per-trade limit (the api's default ignores a tightened one).
    defaultMaxLossPaise: clampRiskPaise(
      acct.defaultRiskPaise,
      limits.status === 200 ? perTradeLimitFromBody(limits.body) : null,
    ),
  };
}

// ---------------------------------------------------------------------------
// Cards
// ---------------------------------------------------------------------------

/** The rupees he typed, as integer paise, by moving the decimal point as text. */
function rupeesToPaise(rupees: string): string | null {
  const match = /^(\d+)(?:\.(\d{1,2}))?$/.exec(rupees.trim());
  if (match === null) return null;
  return `${match[1]}${(match[2] ?? '').padEnd(2, '0')}`.replace(/^0+(?=\d)/, '');
}

/**
 * Card builds go straight through. They used to queue one at a time per
 * server process, across every trader, to hide an api race that answered
 * PRICES_PAUSED on a fresh price. That race was the feed being cleared while
 * it refreshed, fixed in `DbFeed.refresh` (built aside and swapped in, with
 * `test_feed_refresh.py` pinning it), so the queue only made every trader's
 * preview wait for everyone else's (system review, 27 Nov 2026, finding 5).
 */
export function buildCard(request: Request, draft: PreviewDraft): Promise<CardView | Failure> {
  return buildCardNow(request, draft);
}

/**
 * Prices he typed in rupees per unit, as the engine's dollars (rule 1). Read
 * at the api's own rate, from the instrument row's mark in dollars and in
 * paise; fails closed without one. A dollar price sent alongside is replaced.
 */
const LINE_WORD = { stop: 'stop', target: 'target', entry: 'entry price' } as const;

async function inDollars(
  request: Request,
  symbol: string,
  draft: PreviewDraft,
): Promise<PreviewDraft | Failure> {
  const typed = (['stop', 'target', 'entry'] as const).filter(
    (key) => draft[`${key}Rupees`] !== undefined,
  );
  if (typed.length === 0) return draft;
  const paiseFor: Partial<Record<(typeof typed)[number], bigint>> = {};
  for (const key of typed) {
    const paise = rupeesToPaise(draft[`${key}Rupees`] ?? '');
    if (paise === null || !/^[1-9]\d*$/.test(paise)) {
      return fail(422, `Enter your ${LINE_WORD[key]} as a price above zero, in rupees a unit.`);
    }
    paiseFor[key] = BigInt(paise);
  }
  const instruments = await loadInstruments(request);
  if (isFailure(instruments)) return instruments;
  const row = instruments.find((i) => i.symbol === symbol);
  if (row === undefined || row.mark === null || row.markPaise === null) {
    return fail(503, 'There is no rupee price for this right now, so it cannot be priced.');
  }
  const next: PreviewDraft = { ...draft };
  for (const key of typed) {
    const usd = rupeesToPrice(paiseFor[key] ?? 0n, row.mark, row.markPaise, row.tickSize);
    // The rate is fine (it was read above); this line rounds to nothing. That is
    // the trader's number, not a pricing failure.
    if (usd === null) {
      return fail(
        422,
        `That ${LINE_WORD[key]} is too small to be a real price. Pick one nearer the live price.`,
      );
    }
    next[key] = usd;
  }
  return next;
}

async function buildCardNow(
  request: Request,
  typedDraft: PreviewDraft,
): Promise<CardView | Failure> {
  const symbol = API_SYMBOL[typedDraft.instrument];
  if (symbol === undefined) return fail(404, 'Unknown instrument.');
  const converted = await inDollars(request, symbol, typedDraft);
  if (isFailure(converted)) return converted;
  const draft = converted;
  if (draft.stop === undefined || !isDecimal(draft.stop)) {
    return fail(422, 'Enter your stop as a price above zero, in rupees a unit.');
  }
  const riskPaise =
    draft.maxLossPaise !== undefined && /^\d+$/.test(draft.maxLossPaise)
      ? draft.maxLossPaise
      : draft.maxLossRupees !== undefined
        ? rupeesToPaise(draft.maxLossRupees)
        : null;
  if (riskPaise === null || !/^[1-9]\d*$/.test(riskPaise)) {
    return fail(422, 'Set the rupees you accept losing.');
  }
  if (draft.target !== undefined && !isDecimal(draft.target)) {
    return fail(422, 'That target could not be read.');
  }
  const body: Record<string, unknown> = {
    symbol,
    side: sideToApi(draft.side),
    stop: draft.stop,
    risk_paise: Number(riskPaise),
    leverage: draft.leverage,
    expected_days: draft.expectedDays ?? 1,
    margin_mode: draft.marginMode === 'cross' ? 'cross' : 'isolated',
  };
  if (draft.target !== undefined) body.target = draft.target;
  // T14. The engine takes a set entry as a limit at exactly that price, and
  // nothing else: no trigger price, no time in force, no post-only or
  // reduce-only. A draft that asks for one of those is refused here in one
  // sentence rather than placed as something he did not choose.
  if (draft.orderType === 'stop_limit') {
    return fail(422, 'Stop-limit orders are not available yet. Use a limit or a market order.');
  }
  if (draft.flags !== undefined && draft.flags.length > 0) {
    return fail(422, 'Post-only and reduce-only are not available yet.');
  }
  if (draft.orderType === 'limit') {
    if (draft.entry === undefined || !isDecimal(draft.entry)) {
      return fail(422, 'Set the price for your limit order.');
    }
    body.entry = draft.entry;
  }
  const result = await callApi(request, 'POST', '/v1/cards', { body });
  if (result.status !== 200) return refused(result);
  return decodeCard(result.body) ?? fail(502, UNREADABLE);
}

/**
 * The card as the screens' `PreviewResponse`.
 *
 * A limit he set carries the engine's own sentence about it ("fills now" or
 * "waits for its price") as the card's Order row, so what the slide will do is
 * written on the card in the engine's words.
 */
/** The engine's three fee rows, as one figure for the hero's sub-line. */
const FEE_ROWS = ['Entry fee', 'Exit fee at the stop', 'GST on fees'] as const;

/** Paise rounded up to the next whole rupee, the way a fee row is shown. */
function wholeRupeesUp(paise: bigint): bigint {
  const rest = paise % 100n;
  return rest === 0n ? paise : paise - rest + (paise > 0n ? 100n : 0n);
}

/**
 * Entry fee + exit fee at the stop + GST, summed from the engine's own rows,
 * each as the whole rupees it is shown at, so the headline is the sum of what
 * the details list.
 * Undefined unless all three are there as paise, so a missing row never
 * shows a fee figure that is too small.
 */
export function feesWithGst(details: CardView['details']): string | undefined {
  let total = 0n;
  for (const key of FEE_ROWS) {
    const row = details.find((d) => d.key === key);
    if (row?.paise === undefined || !/^-?\d+$/.test(row.paise)) return undefined;
    total += wholeRupeesUp(BigInt(row.paise));
  }
  return total.toString();
}

export function toPreview(card: CardView, instrumentId: string): PreviewResponse {
  // A fee row is shown rounded up to the rupee, the way the headline adds them.
  const details: PreviewResponse['details'] = card.details.map((d) =>
    (FEE_ROWS as readonly string[]).includes(d.key) && d.paise !== undefined
      ? { ...d, round: 'up' as const }
      : { ...d },
  );
  if (card.entryNote !== null) {
    details.push({ key: 'Order', value: card.entryNote });
  }
  return {
    cardId: card.cardId ?? undefined,
    instrument: instrumentId,
    side: card.side,
    title: card.title,
    contracts: card.contracts,
    leverage: card.leverage,
    maxLossPaise: card.maxLossPaise,
    requestedMaxLossPaise: card.requestedMaxLossPaise,
    targetGainPaise: card.targetGainPaise,
    fundingPerDayPaise: card.fundingPerDayPaise,
    feesWithGstPaise: feesWithGst(card.details),
    marginPaise: card.marginPaise,
    nearestSize: card.nearestSize,
    entry: card.entry,
    stop: card.stop,
    target: card.target ?? undefined,
    entryPaise: card.entryPaise,
    stopPaise: card.stopPaise,
    targetPaise: card.targetPaise ?? undefined,
    liquidationPrice: card.liquidationPrice,
    marginMode: card.marginMode,
    marginModes: card.marginModes,
    orderType: card.orderType,
    rests: card.rests,
    sameInBoth: card.sameInBoth,
    safetyLine: card.safetyLine,
    gapWarning: card.gapWarning ?? undefined,
    why: card.why,
    checks: card.checks,
    allowed: card.allowed,
    blockReason: card.blockReason ?? undefined,
    details,
    expiresInSeconds: card.expiresInSeconds,
  };
}

// ---------------------------------------------------------------------------
// Leverage levels
// ---------------------------------------------------------------------------

/** Engine checks 3 and 4: the forced close stays clear, and margin leaves spare. */
const CHECK_FORCED_CLOSE = 3;
const CHECK_SPARE = 4;

/**
 * Which of the five levels are allowed, from five real card builds.
 *
 * Every level is built by the engine, which is what proves the contracts do not
 * move with leverage: only the margin held and the forced-close distance do.
 * (Each build saves a card that expires in ten minutes; a read-only
 * `GET /v1/leverage/context` would avoid that and is filed in the report.)
 */
export async function leverageResponse(
  request: Request,
  options: {
    instrument: string;
    side: Side;
    stop: string;
    maxLossPaise: string;
    marginMode: 'isolated' | 'cross';
    variant: LeverageContextResponse['variant'];
  },
): Promise<LeverageContextResponse | Failure> {
  const cards: (CardView | Failure)[] = [];
  for (const level of [1, 2, 3, 4, 5]) {
    cards.push(
      await buildCard(request, {
        instrument: options.instrument,
        side: options.side,
        stop: options.stop,
        maxLossPaise: options.maxLossPaise,
        leverage: level,
        orderType: 'market',
        marginMode: options.marginMode,
      }),
    );
  }
  const built: CardView[] = [];
  for (const card of cards) {
    if (isFailure(card)) return card;
    built.push(card);
  }

  const levels: LeverageLevel[] = [];
  let defaultChosen = false;
  built.forEach((card, index) => {
    const forced = card.checks.find((c) => c.id === CHECK_FORCED_CLOSE);
    const spare = card.checks.find((c) => c.id === CHECK_SPARE);
    const allowed = forced?.passed === true && spare?.passed === true;
    const isDefault = allowed && !defaultChosen;
    if (isDefault) defaultChosen = true;
    const option = card.marginModes.find((m) => m.mode === options.marginMode);
    levels.push({
      level: index + 1,
      marginPaise: card.marginPaise,
      forcedCloseDistancePct: option === undefined ? '' : `${option.forcedClosePct}%`,
      allowed,
      reason: allowed ? undefined : (forced?.reason ?? spare?.reason),
      isDefault,
    });
  });

  return {
    instrument: options.instrument,
    side: options.side,
    variant: options.variant,
    contracts: built[0].contracts,
    levels,
    // Past-days counts come from the stop-odds route, fetched by the ladder
    // itself. This answer never carries one.
    odds: null,
    blocked: levels.some((l) => l.allowed)
      ? undefined
      : 'Your stop is too far to keep a safe buffer. Move the stop closer or lower the loss.',
  };
}

// ---------------------------------------------------------------------------
// Option A sizing
// ---------------------------------------------------------------------------

/**
 * His stop from Limits, his choice of capital or leverage (`POST /v1/cards/sized`).
 *
 * Sends no stop and no rupee loss: the engine places the stop where his
 * per-trade limit is lost on capital x leverage, builds the card as any other
 * and counts the past days. This translates the draft in and the answer out.
 */
export async function sizedResponse(
  request: Request,
  draft: SizedDraft,
): Promise<SizedResponse | Failure> {
  const symbol = API_SYMBOL[draft.instrument];
  if (symbol === undefined) return fail(404, 'Unknown instrument.');
  if (!(TARGET_MULTIPLES as readonly string[]).includes(draft.targetMultiple)) {
    return fail(422, 'Pick a target of 1.5, 2 or 3 times the stop.');
  }
  const body: Record<string, unknown> = {
    symbol,
    side: sideToApi(draft.side),
    target_multiple: draft.targetMultiple,
  };
  if (draft.leverage !== undefined) {
    if (!Number.isInteger(draft.leverage) || draft.leverage < 1 || draft.leverage > 5) {
      return fail(422, 'Leverage is 1x to 5x.');
    }
    body.leverage = draft.leverage;
  }
  if (draft.capitalPaise !== undefined) {
    if (!/^[1-9]\d{0,9}$/.test(draft.capitalPaise)) return fail(422, 'Put some capital in.');
    body.capital_paise = Number(draft.capitalPaise);
  }
  if (draft.entryRupees !== undefined) {
    // Rupees a unit, read at the api's own rate, as the ticket's preview does.
    const converted = await inDollars(request, symbol, {
      instrument: draft.instrument,
      side: draft.side,
      entryRupees: draft.entryRupees,
      leverage: 1,
      orderType: 'limit',
    });
    if (isFailure(converted)) return converted;
    body.entry = converted.entry;
  } else if (draft.entry !== undefined) {
    if (!isDecimal(draft.entry)) return fail(422, 'Set the price for your limit order.');
    body.entry = draft.entry;
  }
  const result = await callApi(request, 'POST', '/v1/cards/sized', { body });
  if (result.status !== 200) return refused(result);
  const outer = typeof result.body === 'object' && result.body !== null ? result.body : null;
  const card = outer === null ? null : decodeCard((outer as { card?: unknown }).card);
  const extras = decodeSizedExtras(result.body);
  if (card === null || extras === null) return fail(502, UNREADABLE);
  return { preview: toPreview(card, draft.instrument), ...extras };
}

// ---------------------------------------------------------------------------
// Market context
// ---------------------------------------------------------------------------

export async function marketContextResponse(
  request: Request,
  instrumentId: string,
): Promise<MarketContextResponse | Failure> {
  const symbol = API_SYMBOL[instrumentId];
  const spec = findInstrument(instrumentId);
  if (symbol === undefined || spec === undefined) return fail(404, 'Unknown instrument.');
  const now = new Date();
  const [instruments, hourly, calendarReply] = await Promise.all([
    loadInstruments(request),
    callApi(request, 'GET', `/v1/instruments/${symbol}/candles`, {
      query: new URLSearchParams({ interval: '1h', range: '5d' }),
    }),
    callApi(request, 'GET', '/v1/calendar', {
      query: new URLSearchParams({
        instrument: symbol,
        from: now.toISOString(),
        to: new Date(now.getTime() + LOOKAHEAD_DAYS * 86_400_000).toISOString(),
      }),
    }),
  ]);
  if (isFailure(instruments)) return instruments;
  if (hourly.status !== 200) return refused(hourly);
  const row = instruments.find((i) => i.symbol === symbol);
  const bars = decodeCandles(hourly.body);
  if (row === undefined || bars === null) return fail(502, UNREADABLE);

  const last = bars.at(-1);
  const then = bars.length >= 25 ? bars[bars.length - 25] : undefined;
  const lastClose = last === undefined ? null : scalePrice(last.close);
  const thenClose = then === undefined ? null : scalePrice(then.close);
  const move = lastClose === null || thenClose === null ? null : moveBps(thenClose, lastClose);
  if (move === null) return fail(503, 'There is not enough price history for a daily move yet.');
  // The same move in rupees a unit, at the api's rate (rule 1). Left out
  // without a rupee mark: the percentage still stands on its own.
  const markScaled = row.mark === null ? null : scalePrice(row.mark);
  const move24hPaise =
    lastClose === null ||
    thenClose === null ||
    markScaled === null ||
    markScaled <= 0n ||
    row.markPaise === null
      ? undefined
      : roundDiv((lastClose - thenClose) * BigInt(row.markPaise), markScaled).toString();
  const calendar = calendarReply.status === 200 ? decodeCalendar(calendarReply.body) : null;

  return {
    instrument: instrumentId,
    name: spec.plainName,
    move24hBps: move,
    move24hPaise,
    marketOpen: row.marketOpen,
    shutNote: row.marketOpen ? undefined : (row.shutNote ?? undefined),
    // The hand-curated calendar. If it cannot be read, the event line says
    // nothing is entered rather than the whole strip failing: the move and
    // the open/shut state are still true without it.
    nextEvent: calendar === null ? null : nextEventFrom(calendar, symbol, now),
    calendarNote: calendar === null ? undefined : calendarNoteFrom(calendar, now),
    usMarket: calendar === null ? undefined : usMarketFrom(calendar),
  };
}
