/**
 * S16 and T9, from `GET /v1/news` and `GET /v1/research/{symbol}`.
 *
 * Every figure the worker sends is a stamp: a value, a unit, where it came from
 * and when. The news view never carries a direction; "Trade this" opens chart
 * trading with none picked.
 */

import { nullableText, obj, raw, text, list, arrOr, type WireObject } from '../wire';

export interface Stamp {
  value: string;
  unit: string;
  stamp: string;
  /** UTC ISO-8601 as-of time, when the worker sent one. */
  asOf: string | null;
}

export interface NewsRow {
  ref: string;
  instrument: string;
  title: string;
  domain: string;
  url: string;
  published: Stamp;
  moveSincePct: Stamp | null;
  moveRupeesOn10k: Stamp | null;
  stalePriceNote: string | null;
  tradeRoute: string;
}

export interface NewsResponse {
  rows: NewsRow[];
  caption: string;
  answerNote: string;
  names: Record<string, string>;
  updatedNote: Record<string, string>;
  empty: Record<string, string>;
}

export interface ResearchItem {
  label: string;
  value: string;
}

export interface ResearchPanel {
  name: string;
  note: string | null;
  hidden: boolean;
  items: ResearchItem[];
  /** The panel's items as the worker sent them, for `lib/research.ts` to read. */
  rawItems: unknown;
}

export interface ResearchResponse {
  instrument: string;
  name: string;
  panels: ResearchPanel[];
  answerNote: string;
}

function stamp(value: unknown, path: string): Stamp {
  const o = obj(value, path);
  return {
    value: raw(o.value, `${path}.value`),
    unit: text(o.unit, `${path}.unit`),
    stamp: text(o.stamp, `${path}.stamp`),
    asOf: typeof o.as_of === 'string' ? o.as_of : null,
  };
}

function nullableStamp(value: unknown, path: string): Stamp | null {
  return value === null || value === undefined ? null : stamp(value, path);
}

function textMap(value: unknown, path: string): Record<string, string> {
  if (value === undefined || value === null) return {};
  const o = obj(value, path);
  return Object.fromEntries(Object.entries(o).map(([k, v]) => [k, text(v, `${path}.${k}`)]));
}

function row(o: WireObject, path: string): NewsRow {
  const trade = obj(o.trade_this, `${path}.trade_this`);
  const route = raw(trade.route, `${path}.trade_this.route`);
  // The route is ours; refuse anything that is not an in-app chart link.
  if (!route.startsWith('/trade/chart/')) throw new Error(`${path}: unexpected trade route`);
  return {
    ref: raw(o.ref, `${path}.ref`),
    instrument: raw(o.instrument, `${path}.instrument`),
    title: text(o.title, `${path}.title`),
    domain: text(o.domain, `${path}.domain`),
    url: raw(o.url, `${path}.url`),
    published: stamp(o.published, `${path}.published`),
    moveSincePct: nullableStamp(o.move_since, `${path}.move_since`),
    moveRupeesOn10k: nullableStamp(o.move_rupees_on_10k, `${path}.move_rupees_on_10k`),
    stalePriceNote: nullableText(o.stale_price_note, `${path}.stale_price_note`),
    tradeRoute: route,
  };
}

export function decodeNews(value: unknown): NewsResponse {
  const o = obj(value, 'news');
  return {
    rows: list(o.rows, 'news.rows', row),
    caption: text(o.caption, 'news.caption'),
    answerNote: text(o.answer_note, 'news.answer_note'),
    names: textMap(o.names, 'news.names'),
    updatedNote: textMap(o.updated_note, 'news.updated_note'),
    empty: textMap(o.empty, 'news.empty'),
  };
}

function isStamp(v: unknown): v is { value: unknown; unit: unknown; stamp: unknown } {
  return typeof v === 'object' && v !== null && 'stamp' in v && 'value' in v;
}

/** Flatten a panel's items to label/value lines. Stamps read "value unit · source, time". */
function flatten(value: unknown, label: string, out: ResearchItem[]): void {
  if (out.length >= 40) return;
  if (isStamp(value)) {
    out.push({
      label,
      value: `${String(value.value)} ${String(value.unit)} · ${String(value.stamp)}`,
    });
  } else if (Array.isArray(value)) {
    value.forEach((v, i) => flatten(v, `${label} ${i + 1}`, out));
  } else if (typeof value === 'object' && value !== null) {
    for (const [k, v] of Object.entries(value)) flatten(v, label ? `${label} · ${k}` : k, out);
  } else if (value !== null && value !== undefined && value !== '') {
    out.push({ label, value: String(value) });
  }
}

export function decodeResearch(value: unknown): ResearchResponse {
  const o = obj(value, 'research');
  const panels = arrOr(o.panels, 'research.panels').map((p, i) => {
    const po = obj(p, `research.panels[${i}]`);
    const items: ResearchItem[] = [];
    flatten(po.items, '', items);
    return {
      name: raw(po.name, `research.panels[${i}].name`),
      note: nullableText(po.note, `research.panels[${i}].note`),
      hidden: po.hidden === true,
      items: items.map((it) => ({ label: it.label.replaceAll('_', ' '), value: it.value })),
      rawItems: po.items,
    };
  });
  return {
    instrument: raw(o.instrument, 'research.instrument'),
    name: text(o.name, 'research.name'),
    panels,
    answerNote: text(o.answer_note, 'research.answer_note'),
  };
}
