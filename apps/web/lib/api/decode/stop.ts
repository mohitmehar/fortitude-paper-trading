/**
 * What the five STOP endpoints answer, decoded without trust (S26, K5).
 *
 * The rule the rest of `decode/` follows applies here with more force than
 * anywhere else: a screen may say "everything is paused" only when the server
 * said so in exactly the shape it sends on success. Anything else decodes to
 * `null` and the screen says it cannot tell - because the one unacceptable
 * outcome is a trader believing he is stopped when he is not.
 *
 * Every sentence shown comes from the server (`message`, `kept_message`). None
 * is written here, so there is no second copy of the words to drift.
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

function sentence(value: unknown): string | null {
  return typeof value === 'string' && value !== '' ? value : null;
}

function ids(value: unknown): string[] | null {
  if (!Array.isArray(value)) return null;
  const out: string[] = [];
  for (const item of value) {
    if (typeof item !== 'string' || item === '') return null;
    out.push(item);
  }
  return out;
}

export type HaltedOwner = { kind: 'strategy_run' | 'agent'; ownerId: string; was: string };

export type StopReceipt = {
  engagedAt: string;
  halted: HaltedOwner[];
  cancelledEntries: string[];
  cancelledCards: string[];
  keptStops: string[];
  positionsKept: number;
  repeat: boolean;
  message: string;
  /** What is still protected, in the server's words. Null when nothing is open. */
  keptMessage: string | null;
};

export type StopState = {
  stopped: boolean;
  /** Fortitude paused it, not him. The screen must not offer him a resume. */
  byPlatform: boolean;
  message: string | null;
  receipt: StopReceipt | null;
};

export type Resumed = {
  resumed: 'user' | 'strategy_run' | 'agent';
  ownerId: string | null;
  stillHalted: number;
  message: string;
};

export type ClosePreview = {
  /** Null when there is nothing to confirm, so the button cannot be offered. */
  token: string | null;
  expiresAt: string;
  resultPaise: number;
  perPosition: { name: string; paise: number }[];
  blocked: 'stale_price' | 'no_book' | null;
  message: string;
};

export type CloseAllDone = { positionsClosed: number; resultPaise: number; message: string };

function owner(value: unknown): HaltedOwner | null {
  const r = rec(value);
  if (r === null) return null;
  if (r.kind !== 'strategy_run' && r.kind !== 'agent') return null;
  const ownerId = sentence(r.owner_id);
  const was = sentence(r.was);
  return ownerId === null || was === null ? null : { kind: r.kind, ownerId, was };
}

/** `POST /v1/stop`, and the `receipt` inside `GET /v1/stop`. */
export function decodeStopReceipt(body: unknown): StopReceipt | null {
  const r = rec(body);
  if (r === null) return null;
  const engagedAt = sentence(r.engaged_at);
  const message = sentence(r.message);
  const positionsKept = whole(r.positions_kept);
  const cancelledEntries = ids(r.cancelled_entries);
  const cancelledCards = ids(r.cancelled_cards);
  const keptStops = ids(r.kept_stops);
  if (
    engagedAt === null ||
    message === null ||
    positionsKept === null ||
    positionsKept < 0 ||
    cancelledEntries === null ||
    cancelledCards === null ||
    keptStops === null ||
    typeof r.repeat !== 'boolean' ||
    !Array.isArray(r.halted)
  ) {
    return null;
  }
  const halted: HaltedOwner[] = [];
  for (const item of r.halted) {
    const one = owner(item);
    if (one === null) return null;
    halted.push(one);
  }
  const keptMessage = r.kept_message === null ? null : sentence(r.kept_message);
  // A reply that claims open trades and says nothing about their stops is not
  // a reply this screen will dress up: the kept sentence is the reassurance.
  if (positionsKept > 0 && keptMessage === null) return null;
  return {
    engagedAt,
    halted,
    cancelledEntries,
    cancelledCards,
    keptStops,
    positionsKept,
    repeat: r.repeat,
    message,
    keptMessage,
  };
}

/** `GET /v1/stop`. */
export function decodeStopState(body: unknown): StopState | null {
  const r = rec(body);
  if (r === null) return null;
  if (typeof r.stopped !== 'boolean' || typeof r.by_platform !== 'boolean') return null;
  const message = r.message === null ? null : sentence(r.message);
  if (r.message !== null && message === null) return null;
  // Not stopped and a receipt would contradict each other.
  if (!r.stopped && r.receipt !== null) return null;
  let receipt: StopReceipt | null = null;
  if (r.receipt !== null) {
    receipt = decodeStopReceipt(r.receipt);
    if (receipt === null) return null;
  }
  return { stopped: r.stopped, byPlatform: r.by_platform, message, receipt };
}

/** `POST /v1/stop/resume`. */
export function decodeResumed(body: unknown): Resumed | null {
  const r = rec(body);
  if (r === null) return null;
  if (r.resumed !== 'user' && r.resumed !== 'strategy_run' && r.resumed !== 'agent') return null;
  const message = sentence(r.message);
  const stillHalted = whole(r.still_halted);
  if (message === null || stillHalted === null || stillHalted < 0) return null;
  const ownerId = r.owner_id === null ? null : sentence(r.owner_id);
  if (r.owner_id !== null && ownerId === null) return null;
  return { resumed: r.resumed, ownerId, stillHalted, message };
}

/** `POST /v1/stop/close-all/preview`. */
export function decodeClosePreview(body: unknown): ClosePreview | null {
  const r = rec(body);
  if (r === null) return null;
  const message = sentence(r.message);
  const expiresAt = sentence(r.expires_at);
  const resultPaise = whole(r.result_paise);
  if (message === null || expiresAt === null || resultPaise === null) return null;
  if (r.blocked !== null && r.blocked !== 'stale_price' && r.blocked !== 'no_book') {
    return null;
  }
  const token = r.token === null ? null : sentence(r.token);
  if (r.token !== null && token === null) return null;
  // A blocked preview that still hands back something to confirm is a reply
  // this screen refuses to act on.
  if (token !== null && r.blocked !== null) return null;
  if (!Array.isArray(r.per_position)) return null;
  const perPosition: { name: string; paise: number }[] = [];
  for (const item of r.per_position) {
    const row = rec(item);
    const name = row === null ? null : sentence(row.key);
    const paise = row === null ? null : whole(row.paise);
    if (name === null || paise === null) return null;
    perPosition.push({ name, paise });
  }
  return {
    token,
    expiresAt,
    resultPaise,
    perPosition,
    blocked: r.blocked as ClosePreview['blocked'],
    message,
  };
}

/** `POST /v1/stop/close-all`. */
export function decodeCloseAllDone(body: unknown): CloseAllDone | null {
  const r = rec(body);
  if (r === null) return null;
  const message = sentence(r.message);
  const positionsClosed = whole(r.positions_closed);
  const resultPaise = whole(r.result_paise);
  if (message === null || positionsClosed === null || positionsClosed < 0) return null;
  return resultPaise === null ? null : { positionsClosed, resultPaise, message };
}
