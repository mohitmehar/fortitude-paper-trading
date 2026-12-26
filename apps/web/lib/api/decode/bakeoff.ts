/**
 * `GET /v1/admin/bakeoff` (Z3), as `fortitude_api.admin_reports.build_bakeoff`
 * sends it: one row per way to trade, a cell per starting point, and the pass
 * bars the server already judged. The screen never judges a bar itself.
 *
 * Rates arrive as decimal strings ("0.74"), or as "n<3" when a cell has too
 * few traders to show; the clarity score is a mean out of 5; the AI cost is
 * integer paise per active trader per week.
 */

import { obj, type WireObject } from '../wire';

export const BAKEOFF_MODES = ['manual', 'chart', 'rules', 'agent', 'strategy'] as const;
export type BakeoffModeId = (typeof BAKEOFF_MODES)[number];

export const MODE_LABELS: Readonly<Record<string, string>> = {
  manual: 'Simple ticket',
  chart: 'Chart',
  rules: 'Plain-words rules',
  agent: 'Thesis agent',
  strategy: 'Marketplace strategy',
};

export const STARTING_POINT_LABELS: Readonly<Record<string, string>> = {
  charts: 'Charts',
  news: 'News',
  research: 'Research',
  link: 'A link',
  strategy: 'A strategy',
  all: 'Everyone',
};

/** The PRD's pass bars, as words for the header. The server holds the numbers. */
export const BAR_WORDS = {
  repeat_use: '4+ of 10',
  completion: '60%+',
  clarity: '4+ of 5',
  missed_approvals: 'under 30%',
  safety: 'zero',
  cost: 'under ₹100',
} as const;

export interface BakeoffCellView {
  traders: number;
  repeatUse: number;
  completion: string | null;
  clarity: string | null;
  missedApprovals: string | null;
  safetyIncidents: number;
  /** Integer paise, "Everyone" cell only. */
  costPaise: string | null;
}

export interface BakeoffModeView {
  mode: string;
  label: string;
  noData: string | null;
  cells: Record<string, BakeoffCellView>;
  bars: Record<string, boolean | null> | null;
  flagged: boolean;
  hoursNote: string | null;
}

export interface BakeoffReadout {
  from: string;
  to: string;
  weeks: string;
  rows: BakeoffModeView[];
  warning: string | null;
}

function str(v: unknown): string | null {
  return typeof v === 'string' ? v : null;
}

function n(v: unknown): number {
  return typeof v === 'number' && Number.isInteger(v) ? v : 0;
}

function cell(v: unknown): BakeoffCellView | null {
  if (typeof v !== 'object' || v === null) return null;
  const c = v as WireObject;
  const cost = str(c.ai_cost_per_active_trader_week_paise);
  return {
    traders: n(c.traders),
    repeatUse: n(c.repeat_use),
    completion: str(c.completion),
    clarity: str(c.clarity),
    missedApprovals: str(c.missed_approvals),
    safetyIncidents: n(c.safety_incidents),
    costPaise: cost !== null && /^\d+$/.test(cost) ? cost : null,
  };
}

export function decodeBakeoff(value: unknown): BakeoffReadout {
  const o = obj(value, 'bakeoff');
  const rows = Array.isArray(o.rows) ? o.rows : [];
  return {
    from: str(o.from) ?? '',
    to: str(o.to) ?? '',
    weeks: str(o.weeks) ?? '',
    warning: str(o.warning),
    rows: rows.map((r, i) => {
      const row = obj(r, `bakeoff.rows[${i}]`);
      const mode = str(row.mode) ?? '';
      const cellsIn = typeof row.cells === 'object' && row.cells !== null ? row.cells : {};
      const cells: Record<string, BakeoffCellView> = {};
      for (const [k, v] of Object.entries(cellsIn)) {
        const c = cell(v);
        if (c !== null) cells[k] = c;
      }
      const barsIn = row.bars;
      const bars =
        typeof barsIn === 'object' && barsIn !== null
          ? Object.fromEntries(
              Object.entries(barsIn as Record<string, unknown>).map(([k, b]) => [
                k,
                typeof b === 'boolean' ? b : null,
              ]),
            )
          : null;
      return {
        mode,
        label: MODE_LABELS[mode] ?? mode,
        noData: str(row.no_data),
        cells,
        bars,
        flagged: row.flagged === true,
        hoursNote: str(row.hours_note),
      };
    }),
  };
}

/** "0.74" -> "74%". String arithmetic only; "n<3" and null pass through. */
export function asPercent(rate: string | null): string | null {
  if (rate === null) return null;
  const m = /^(\d+)(?:\.(\d+))?$/.exec(rate);
  if (m === null) return rate;
  const frac = (m[2] ?? '').padEnd(2, '0');
  const whole = Number(m[1]) * 100 + Number(frac.slice(0, 2));
  return `${whole}%`;
}
