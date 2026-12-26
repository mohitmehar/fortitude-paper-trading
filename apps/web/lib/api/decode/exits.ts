/**
 * What the four exit endpoints answer, decoded without trust (S25, O6).
 *
 * Same rule as `decode/stop.ts`: a screen may say "closed" or "stop moved"
 * only when the server said so in exactly the shape it sends on success.
 * Anything else decodes to `null` and the screen says it cannot tell. Every
 * sentence shown is the server's `message`; none is written here.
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

function text(value: unknown): string | null {
  return typeof value === 'string' && value !== '' ? value : null;
}

/** `null` is a real answer here ("not known"); `undefined` means the field was wrong. */
function optionalWhole(value: unknown): number | null | undefined {
  if (value === null) return null;
  return whole(value) ?? undefined;
}

const PRICE = /^\d+(\.\d+)?$/;

export type CloseOnePreview = {
  symbol: string;
  displayName: string;
  /** Null when the book cannot take the whole close: there is no honest figure. */
  resultPaise: number | null;
  priceAgeSeconds: number | null;
  /** Too old to open a trade on. Closing is still allowed (rule 11). */
  stale: boolean;
  message: string;
  details: { key: string; value: string }[];
};

export type ClosedOne = {
  orderId: string;
  resultPaise: number;
  stillOpen: number;
  message: string;
};

export type StopMovedView = {
  orderId: string;
  stopPrice: string;
  direction: 'tightened' | 'widened' | 'unchanged';
  /** What the trade ends at if the stop fills: negative is a loss. */
  lossAtStopPaise: number | null;
  /** The same figure for the stop it replaced. Null when the api did not send it. */
  previousLossAtStopPaise: number | null;
  /** Rupees at risk at the new stop, as Positions shows them: positive is a loss. */
  atRiskPaise: number | null;
  /** The same at the stop it replaced. */
  previousAtRiskPaise: number | null;
  message: string;
};

/** `GET /v1/positions/{symbol}/stop-preview`: what a stop would cost, before it is moved. */
export type StopPreviewView = {
  /** What the trade ends at if that stop fills: negative is a loss. Null when not known. */
  lossAtStopPaise: number | null;
  /** Rupees at risk at that stop, as Positions shows them: positive is a loss. */
  atRiskPaise: number | null;
  /** Would the api take this move right now. */
  allowed: boolean;
  /** The api's refusal sentence when it would not. */
  message: string | null;
};

export type EntryCancelledView = {
  orderId: string;
  filledContracts: number;
  message: string;
};

export function decodeCloseOnePreview(body: unknown): CloseOnePreview | null {
  const b = rec(body);
  if (b === null) return null;
  const symbol = text(b.symbol);
  const displayName = text(b.display_name);
  const resultPaise = optionalWhole(b.result_paise);
  const priceAgeSeconds = optionalWhole(b.price_age_seconds);
  const message = text(b.message);
  if (
    symbol === null ||
    displayName === null ||
    resultPaise === undefined ||
    priceAgeSeconds === undefined ||
    typeof b.stale !== 'boolean' ||
    message === null ||
    !Array.isArray(b.details)
  ) {
    return null;
  }
  const details: { key: string; value: string }[] = [];
  for (const item of b.details) {
    const d = rec(item);
    const key = text(d?.key);
    const value = text(d?.value);
    if (key === null || value === null) return null;
    details.push({ key, value });
  }
  return { symbol, displayName, resultPaise, priceAgeSeconds, stale: b.stale, message, details };
}

export function decodeClosedOne(body: unknown): ClosedOne | null {
  const b = rec(body);
  if (b === null) return null;
  const orderId = text(b.order_id);
  const resultPaise = whole(b.result_paise);
  const stillOpen = whole(b.still_open);
  const message = text(b.message);
  if (orderId === null || resultPaise === null || stillOpen === null || message === null) {
    return null;
  }
  return { orderId, resultPaise, stillOpen, message };
}

export function decodeStopMoved(body: unknown): StopMovedView | null {
  const b = rec(body);
  if (b === null) return null;
  const orderId = text(b.order_id);
  const stopPrice = text(b.stop_price);
  const lossAtStopPaise = optionalWhole(b.loss_at_stop_paise);
  const message = text(b.message);
  const direction = b.direction;
  if (
    orderId === null ||
    stopPrice === null ||
    !PRICE.test(stopPrice) ||
    lossAtStopPaise === undefined ||
    message === null ||
    (direction !== 'tightened' && direction !== 'widened' && direction !== 'unchanged')
  ) {
    return null;
  }
  const previous = optionalWhole(b.previous_loss_at_stop_paise);
  const atRisk = optionalWhole(b.at_risk_paise);
  const previousAtRisk = optionalWhole(b.previous_at_risk_paise);
  return {
    orderId,
    stopPrice,
    direction,
    lossAtStopPaise,
    previousLossAtStopPaise: previous === undefined ? null : previous,
    atRiskPaise: atRisk ?? null,
    previousAtRiskPaise: previousAtRisk ?? null,
    message,
  };
}

export function decodeStopPreview(body: unknown): StopPreviewView | null {
  const b = rec(body);
  if (b === null) return null;
  const lossAtStopPaise = optionalWhole(b.loss_at_stop_paise);
  if (lossAtStopPaise === undefined) return null;
  const atRisk = optionalWhole(b.at_risk_paise);
  // An older api sent only the figure: no verdict is read as "allowed", and
  // the move itself is still checked by the api either way (rule 5).
  const allowed = b.allowed === false ? false : true;
  const message = allowed ? null : text(b.message);
  return { lossAtStopPaise, atRiskPaise: atRisk ?? null, allowed, message };
}

/**
 * "If the stop hits", as a result (negative is a loss): the rupees at risk the
 * risk engine judges a stop by, the Positions screen's own figure, when the
 * api sent it; else the figure it sent before it had one.
 */
export function ifStopHitsPaise(view: {
  atRiskPaise: number | null;
  lossAtStopPaise: number | null;
}): number | null {
  if (view.atRiskPaise !== null) return view.atRiskPaise === 0 ? 0 : -view.atRiskPaise;
  return view.lossAtStopPaise;
}

export function decodeEntryCancelled(body: unknown): EntryCancelledView | null {
  const b = rec(body);
  if (b === null) return null;
  const orderId = text(b.order_id);
  const filledContracts = whole(b.filled_contracts);
  const message = text(b.message);
  if (orderId === null || filledContracts === null || message === null) return null;
  return { orderId, filledContracts, message };
}
