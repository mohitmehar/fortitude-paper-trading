import { MoneyText, Pill, cn } from '@fortitude/ui';

import {
  BAR_WORDS,
  STARTING_POINT_LABELS,
  asPercent,
  type BakeoffModeView,
  type BakeoffReadout,
} from '../../lib/api/decode/bakeoff';

/**
 * S34 (Z3), the bake-off readout from `GET /v1/admin/bakeoff`, in the design's
 * table (`docs/design/kisa/admin.html`, "Five ways to trade, compared").
 *
 * Pass and miss are the server's judgement (`bars`), shown in words as well as
 * colour. A cell with too few traders reads "n<3", as the api sends it. A way
 * that misses a bar is reworked, not dropped.
 */

const COLS: { key: keyof typeof BAR_WORDS; head: string }[] = [
  { key: 'repeat_use', head: 'Repeat use' },
  { key: 'completion', head: 'Completion' },
  { key: 'clarity', head: 'Clarity' },
  { key: 'missed_approvals', head: 'Missed approvals' },
  { key: 'safety', head: 'Safety' },
  { key: 'cost', head: 'AI cost a week' },
];

function Mark({ pass }: { pass: boolean | null | undefined }) {
  if (pass === true) return <span className="sr-only"> (passes)</span>;
  if (pass === false) return <span className="sr-only"> (misses)</span>;
  return null;
}

function value(row: BakeoffModeView, key: keyof typeof BAR_WORDS) {
  const all = row.cells.all;
  if (all === undefined) return null;
  switch (key) {
    case 'repeat_use':
      return `${all.repeatUse} of ${all.traders}`;
    case 'completion':
      return asPercent(all.completion);
    case 'clarity':
      return all.clarity;
    case 'missed_approvals':
      return asPercent(all.missedApprovals);
    case 'safety':
      return String(all.safetyIncidents);
    case 'cost':
      return all.costPaise === null ? null : <MoneyText paise={all.costPaise} whole />;
  }
}

export function BakeoffReadoutTable({ data }: { data: BakeoffReadout }) {
  const points = Object.keys(STARTING_POINT_LABELS).filter((p) => p !== 'all');
  return (
    <>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[720px] border-collapse text-sm">
          <thead>
            <tr className="text-fg-3 border-line border-b text-left text-xs">
              <th className="py-2 pr-3 font-semibold">Way to trade</th>
              {COLS.map((c) => (
                <th key={c.key} className="num py-2 pr-3 text-right font-semibold">
                  {c.head}
                  <br />
                  <span className="font-normal">{BAR_WORDS[c.key]}</span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {data.rows.map((row) => (
              <tr key={row.mode} className="border-line border-b last:border-b-0">
                <td className="py-2.5 pr-3">
                  <b>{row.label}</b>
                  {row.flagged ? (
                    <Pill tone="warning" className="ml-2">
                      Flagged
                    </Pill>
                  ) : null}
                  {row.hoursNote ? <div className="text-fg-3 text-xs">{row.hoursNote}</div> : null}
                </td>
                {row.noData !== null ? (
                  <td colSpan={COLS.length} className="text-fg-3 py-2.5 text-right">
                    {row.noData}
                  </td>
                ) : (
                  COLS.map((c) => {
                    const pass = row.bars?.[c.key];
                    const v = value(row, c.key);
                    return (
                      <td
                        key={c.key}
                        className={cn(
                          'num py-2.5 pr-3 text-right font-semibold',
                          pass === true && 'text-up',
                          pass === false && 'text-down',
                          (pass === null || pass === undefined) && 'text-fg-3 font-normal',
                        )}
                      >
                        {v ?? '—'}
                        <Mark pass={pass} />
                      </td>
                    );
                  })
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <details className="border-line group mt-4 border-t">
        <summary className="text-fg-2 flex min-h-11 cursor-pointer list-none items-center justify-between text-sm font-semibold [&::-webkit-details-marker]:hidden">
          By where each trader started
          <span aria-hidden="true" className="text-fg-3 text-lg">
            +
          </span>
        </summary>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[640px] border-collapse text-[13px]">
            <thead>
              <tr className="text-fg-3 border-line border-b text-left text-xs">
                <th className="py-2 pr-3 font-semibold">Way to trade</th>
                {points.map((p) => (
                  <th key={p} className="py-2 pr-3 text-right font-semibold">
                    {STARTING_POINT_LABELS[p]}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {data.rows.map((row) => (
                <tr key={row.mode} className="border-line border-b last:border-b-0">
                  <td className="py-2 pr-3">{row.label}</td>
                  {points.map((p) => {
                    const c = row.cells[p];
                    return (
                      <td key={p} className="num text-fg-2 py-2 pr-3 text-right">
                        {c === undefined
                          ? '—'
                          : `${c.traders} · ${asPercent(c.completion) ?? '—'} done`}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
          <p className="text-fg-3 mt-2 text-xs">
            Traders in each group, and how many who started a trade finished it. Groups under three
            traders show n&lt;3.
          </p>
        </div>
      </details>

      {data.warning ? <p className="text-amber mt-3 text-[13px]">{data.warning}.</p> : null}
      <p className="text-fg-3 mt-2 text-xs">
        A way that misses a bar is reworked, not dropped, in the beta. A safety incident switches it
        off until the fix passes.
      </p>
    </>
  );
}
