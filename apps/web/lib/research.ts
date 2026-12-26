/**
 * The research panels (`GET /v1/research/{symbol}`, T9) read into the shapes
 * the news screen draws.
 *
 * Pure. Every figure the worker sends is a `Stamped` value: a value, a unit, a
 * source and a time. A figure that arrives without its stamp is dropped here
 * rather than drawn bare, because "no figure without a source and a time" is
 * the rule the panels exist to keep (spec 05). Nothing here computes a view on
 * price; the only arithmetic is choosing which already-computed number to show.
 */

export interface StampedValue {
  value: string;
  unit: string;
  source: string;
  sourceUrl: string | null;
  /** "14 Nov 2026 17:40 IST", the worker's own wording of the as-of time. */
  stamp: string;
}

function rec(value: unknown): Record<string, unknown> | null {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

export function stamped(value: unknown): StampedValue | null {
  const r = rec(value);
  if (r === null) return null;
  if (
    typeof r.value !== 'string' ||
    typeof r.unit !== 'string' ||
    typeof r.source !== 'string' ||
    typeof r.stamp !== 'string' ||
    r.source.trim() === ''
  ) {
    return null;
  }
  const url =
    typeof r.source_url === 'string' && r.source_url.startsWith('https://') ? r.source_url : null;
  return { value: r.value, unit: r.unit, source: r.source, sourceUrl: url, stamp: r.stamp };
}

/** A decimal string, or null. Never parsed to a float. */
function decimal(text: string): string | null {
  return /^-?\d+(\.\d+)?$/.test(text.trim()) ? text.trim() : null;
}

/** An integer string (paise), or null. */
function integer(text: string): bigint | null {
  return /^-?\d+$/.test(text.trim()) ? BigInt(text.trim()) : null;
}

export interface BehavesView {
  typicalDayPct: { pct: string; stamp: StampedValue } | null;
  typicalHourPct: { pct: string; stamp: StampedValue } | null;
  todayPct: { pct: string; stamp: StampedValue } | null;
  /** Integer paise a day on a ₹10,000 position. Positive means longs pay. */
  fundingPerDayOn10k: { paise: bigint; stamp: StampedValue } | null;
  fundingWeekPerDayOn10k: { paise: bigint; stamp: StampedValue } | null;
  /** Integer paise at the mark: everyone's open trades together. */
  openInterest: { paise: bigint; stamp: StampedValue } | null;
  openInterestWeekAgo: { paise: bigint; stamp: StampedValue } | null;
}

function pctOf(value: unknown): { pct: string; stamp: StampedValue } | null {
  const s = stamped(value);
  if (s === null) return null;
  const pct = decimal(s.value);
  return pct === null ? null : { pct, stamp: s };
}

function paiseOf(value: unknown): { paise: bigint; stamp: StampedValue } | null {
  const s = stamped(value);
  if (s === null) return null;
  const paise = integer(s.value);
  return paise === null ? null : { paise, stamp: s };
}

export function behavesFrom(items: unknown): BehavesView {
  const r = rec(items) ?? {};
  return {
    typicalDayPct: pctOf(r.typical_day_move),
    typicalHourPct: pctOf(r.typical_hour_move),
    todayPct: pctOf(r.today_move),
    fundingPerDayOn10k: paiseOf(r.funding_now),
    fundingWeekPerDayOn10k: paiseOf(r.funding_7d_mean),
    openInterest: paiseOf(r.open_interest_now),
    openInterestWeekAgo: paiseOf(r.open_interest_7d_ago),
  };
}

export interface ReactionHorizon {
  events: number;
  /** Absent when there were too few past events to say anything. */
  medianPct?: string;
  lowPct?: string;
  highPct?: string;
  pastTypicalStop?: number;
  note?: string;
  stamp: StampedValue | null;
}

export interface ReactionView {
  kind: string;
  after1h: ReactionHorizon | null;
  after24h: ReactionHorizon | null;
  note?: string;
}

function horizon(value: unknown): ReactionHorizon | null {
  const r = rec(value);
  if (r === null) return null;
  const n = stamped(r.n);
  const events = n === null ? 0 : Number.parseInt(n.value, 10) || 0;
  const out: ReactionHorizon = { events, stamp: n };
  if (typeof r.note === 'string') out.note = r.note;
  const median = pctOf(r.median);
  const low = pctOf(r.low);
  const high = pctOf(r.high);
  if (median && low && high) {
    out.medianPct = median.pct;
    out.lowPct = low.pct;
    out.highPct = high.pct;
    out.stamp = median.stamp;
  }
  const past = stamped(r.went_past_a_typical_stop);
  if (past !== null) {
    const n2 = Number.parseInt(past.value, 10);
    if (Number.isFinite(n2)) out.pastTypicalStop = n2;
  }
  return out;
}

export function reactionsFrom(items: unknown): ReactionView[] {
  const r = rec(items) ?? {};
  return Object.entries(r).map(([kind, value]) => {
    const v = rec(value) ?? {};
    const out: ReactionView = {
      kind,
      after1h: horizon(v.after_1h),
      after24h: horizon(v.after_24h),
    };
    if (typeof v.note === 'string') out.note = v.note;
    return out;
  });
}

export interface DatedItem {
  title: string;
  when: StampedValue;
}

export interface FilingsView {
  next: DatedItem | { note: string } | null;
  last: DatedItem | { note: string } | null;
  filings: { form: string; filed: StampedValue }[];
}

function dated(value: unknown): DatedItem | { note: string } | null {
  const r = rec(value);
  if (r === null) return null;
  if (typeof r.note === 'string') return { note: r.note };
  const when = stamped(r.when);
  if (typeof r.title !== 'string' || when === null) return null;
  return { title: r.title, when };
}

export function filingsFrom(items: unknown): FilingsView {
  const r = rec(items) ?? {};
  const list = Array.isArray(r.filings) ? r.filings : [];
  const filings = list.flatMap((f) => {
    const fr = rec(f);
    const filed = fr === null ? null : stamped(fr.filed);
    return fr !== null && typeof fr.form === 'string' && filed !== null
      ? [{ form: fr.form, filed }]
      : [];
  });
  return { next: dated(r.next_earnings), last: dated(r.last_earnings), filings };
}

export interface MacroRow {
  id: string;
  title: string;
  latest: StampedValue;
  change1m: StampedValue | null;
}

export function macroFrom(items: unknown): MacroRow[] {
  const r = rec(items) ?? {};
  return Object.entries(r).flatMap(([id, value]) => {
    const v = rec(value);
    const latest = v === null ? null : stamped(v.latest);
    if (v === null || typeof v.title !== 'string' || latest === null) return [];
    return [{ id, title: v.title, latest, change1m: stamped(v.change_1m) }];
  });
}

/** "CPI", "FOMC" ... as a trader reads them. Unknown kinds pass through. */
export const EVENT_KIND_WORDS: Readonly<Record<string, string>> = {
  CPI: 'US inflation (CPI)',
  FOMC: 'Fed rate decision (FOMC)',
  JOBS: 'US jobs report',
  CLAIMS: 'US weekly jobless claims',
  EIA: 'US crude stocks (EIA)',
  OPEC: 'OPEC+ meeting',
  RBI: 'RBI policy',
  earnings: 'Earnings',
};

/**
 * "1.6%" -> the absolute percent as written, sign dropped. The reaction
 * figures are sizes of a move "either way", so a sign would mislead.
 */
export function absPct(pct: string): string {
  return pct.startsWith('-') ? pct.slice(1) : pct;
}

/**
 * A percent of ₹10,000 in integer paise: 1.25% -> 12500 paise (₹125).
 * Done on the decimal string, so no float touches a rupee figure.
 */
export function pctOn10kPaise(pct: string): bigint | null {
  const m = /^(-?)(\d+)(?:\.(\d+))?$/.exec(pct.trim());
  if (m === null) return null;
  // ₹10,000 = 1,000,000 paise; 1% of it = 10,000 paise. Keep 4 decimals of the percent.
  const frac = (m[3] ?? '').padEnd(4, '0').slice(0, 4);
  const hundredths = BigInt(m[2]) * 10_000n + BigInt(frac === '' ? '0' : frac);
  const paise = hundredths; // (pct * 10^4) * 10,000 paise / 10^4
  return m[1] === '-' ? -paise : paise;
}
