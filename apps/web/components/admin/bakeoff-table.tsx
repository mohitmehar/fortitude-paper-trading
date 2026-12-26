import { Callout, Pill } from '@fortitude/ui';

import { FixHours } from './fix-hours';
import type { BakeoffResponse } from '../../lib/wire/admin';

/**
 * S34, the bake-off readout (Z3).
 *
 * Rows are the five modes, and each row carries the six signals with its own
 * pass or fail against its bar. Below that, the same modes by starting point,
 * value only, because a cell is not judged — only a mode is. A cell with fewer
 * than 3 traders behind it reads "n&lt;3" rather than a rate that would be
 * noise.
 *
 * On a phone the signals are a list per mode and the starting points are one
 * table that scrolls sideways inside its own box, so the page itself never
 * scrolls sideways.
 */

export function BakeoffTable({ data }: { data: BakeoffResponse }) {
  return (
    <div className="flex flex-col gap-5">
      <p className="text-fg-2 text-[13px]">
        <span className="num">{data.from}</span> to <span className="num">{data.to}</span>. One
        query over the event table.
      </p>

      {data.warnings.map((warning) => (
        <Callout key={warning} tone="warning">
          {warning}
        </Callout>
      ))}

      <section className="flex flex-col gap-3">
        <h2 className="text-base font-semibold">Each way of trading, against its bar</h2>
        {data.rows.map((row) => (
          <div key={row.mode} className="rounded-card border-line-strong bg-raised border p-4">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="text-sm font-medium">{row.label}</h3>
              {row.flag === undefined ? null : <Pill tone="warning">Flagged</Pill>}
              <span className="ml-auto">
                <FixHours mode={row.mode} hours={row.fixHours} />
              </span>
            </div>
            {row.fixHours === null ? (
              <p className="text-fg-3 mt-1 text-[13px]">
                Hours to fix: not entered, so the cost bar is only half judged.
              </p>
            ) : null}
            {row.flag === undefined ? null : (
              <p className="text-amber mt-1 text-[13px]">{row.flag}</p>
            )}
            <dl className="mt-3 grid gap-2 sm:grid-cols-2">
              {row.signals.map((signal) => (
                <div
                  key={signal.id}
                  className={`rounded-section border px-3.5 py-2.5 ${
                    signal.passes === false ? 'border-down/45 bg-risk-band' : 'border-line bg-high'
                  }`}
                >
                  <dt className="text-fg-2 text-[13px]">{signal.label}</dt>
                  <dd className="m-0 mt-0.5 flex flex-wrap items-baseline gap-2">
                    <span className="num text-sm font-medium">{signal.value ?? 'No data'}</span>
                    <span className="text-fg-3 text-xs">
                      {signal.bar}
                      {signal.passes === null
                        ? ' · cannot be judged yet'
                        : signal.passes
                          ? ' · met'
                          : ' · not met'}
                    </span>
                  </dd>
                </div>
              ))}
            </dl>
          </div>
        ))}
      </section>

      <section className="rounded-card border-line-strong bg-raised border p-4">
        <h2 className="text-base font-semibold">Where they started</h2>
        <p className="text-fg-2 mb-3 mt-1 text-[13px]">
          How many finished what they started, by where they came in. A cell with fewer than 3
          traders behind it is left as n&lt;3.
        </p>
        <div className="-mx-4 overflow-x-auto px-4">
          <table className="w-full min-w-[32rem] border-collapse text-sm">
            <thead>
              <tr>
                <th
                  scope="col"
                  className="text-fg-3 border-line border-b py-2 pr-3 text-left text-[13px] font-normal"
                >
                  Way of trading
                </th>
                {data.startingPoints.map((point) => (
                  <th
                    key={point.id}
                    scope="col"
                    className="text-fg-3 border-line border-b px-3 py-2 text-right text-[13px] font-normal"
                  >
                    {point.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {data.rows.map((row) => (
                <tr key={row.mode}>
                  <th
                    scope="row"
                    className="border-line border-b py-2 pr-3 text-left text-sm font-normal"
                  >
                    {row.label}
                  </th>
                  {data.startingPoints.map((point) => (
                    <td
                      key={point.id}
                      className="border-line num border-b px-3 py-2 text-right text-sm"
                    >
                      {row.byStartingPoint[point.id] ?? '—'}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <p className="text-fg-3 text-[13px]">{data.flagNote}</p>

      <button
        type="button"
        disabled
        title="Arrives when the readout query is connected"
        className="rounded-control border-line-strong text-fg-2 min-h-11 self-start border px-4 text-sm disabled:opacity-60"
      >
        Download CSV (not connected yet)
      </button>
    </div>
  );
}
