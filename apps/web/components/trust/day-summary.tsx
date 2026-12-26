import Link from 'next/link';

import { MoneyText } from '@fortitude/ui';

import type { DaySummary } from '../../lib/wire/trust';

/**
 * C3, the daily summary, as the 20:00 job stored it (`GET /v1/summary/{day}`).
 *
 * Every figure is the api's, worked out from his own records: the net result
 * of the trades that closed that day and what was still open. Nothing here is
 * added up in the browser; a line per trade is the stored line.
 *
 * Left out of the design for want of a source: the per-owner lines ("Oil
 * thesis", "Gold dip buyer"), because the stored body says which instrument
 * each trade was, not which rule, strategy or agent opened it.
 */

function dayLabel(day: string): string {
  const at = new Date(`${day}T00:00:00Z`);
  if (!Number.isFinite(at.getTime())) return day;
  return new Intl.DateTimeFormat('en-IN', {
    timeZone: 'UTC',
    weekday: 'short',
    day: 'numeric',
    month: 'short',
  }).format(at);
}

/** `long`/`short` on the wire; up and down on the screen. */
function way(side: string): string {
  return side === 'long' ? 'Up' : side === 'short' ? 'Down' : side;
}

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

export function DaySummaryCard({
  summary,
  headingLevel = 2,
}: {
  summary: DaySummary;
  headingLevel?: 1 | 2;
}) {
  const Heading = headingLevel === 1 ? 'h1' : 'h2';
  const net = summary.netPaise;
  const tail = [
    plural(summary.closedCount, 'trade closed', 'trades closed'),
    summary.openCount === 0
      ? 'nothing still open'
      : summary.unprotectedCount === 0
        ? `${plural(summary.openCount, 'trade', 'trades')} still open, each with its stop`
        : `${plural(summary.openCount, 'trade', 'trades')} still open, ${summary.unprotectedCount} without a stop`,
    'fees already counted',
  ].join(' · ');

  return (
    <section
      aria-label="Daily summary"
      className="rounded-card border-line-strong bg-raised shadow-lift grid gap-6 border p-5 sm:p-7 md:grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)]"
    >
      <div>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <Heading className="text-fg-3 text-xs font-semibold uppercase tracking-[0.06em]">
            Your summary · {dayLabel(summary.tradingDay)}
          </Heading>
          <span className="bg-paper-2 text-fg-2 rounded-full px-2.5 py-0.5 text-xs font-semibold">
            Not real money
          </span>
        </div>
        <p className="text-fg-2 mt-2 text-sm">
          {summary.closedCount === 0 ? 'Nothing closed that day.' : 'That trading day, you made'}
        </p>
        {summary.closedCount === 0 ? null : (
          <p className="mt-1.5">
            <MoneyText
              paise={net}
              whole
              signed
              size="xl"
              tone={net.startsWith('-') ? 'down' : net === '0' ? 'default' : 'up'}
            />
          </p>
        )}
        <p className="text-fg-2 mt-2.5 text-sm">{tail}</p>
        <Link
          href="/positions"
          className="border-line-faint bg-raised hover:bg-hover mt-4 inline-flex min-h-11 items-center rounded-full border px-5 text-sm font-semibold"
        >
          See your trades
        </Link>
      </div>
      {summary.trades.length === 0 && summary.open.length === 0 ? null : (
        <ul className="divide-line flex flex-col divide-y self-start text-sm">
          {summary.trades.map((t) => (
            <li key={t.orderId} className="flex items-baseline justify-between gap-3 py-2.5">
              <span>
                <b className="font-semibold">{t.instrument}</b>
                <span className="text-fg-2 block text-[13px]">{way(t.direction)}, closed</span>
              </span>
              <MoneyText
                paise={t.netPaise}
                whole
                signed
                tone={t.netPaise.startsWith('-') ? 'down' : 'up'}
                className="font-semibold"
              />
            </li>
          ))}
          {summary.open.map((o, i) => (
            <li
              key={`${o.instrument}-${i}`}
              className="flex items-baseline justify-between gap-3 py-2.5"
            >
              <span>
                <b className="font-semibold">{o.instrument}</b>
                <span className="text-fg-2 block text-[13px]">
                  {way(o.side)}, still open{o.protected ? '' : ', without a stop'}
                </span>
              </span>
              <span className="text-fg-3">Open</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/** The trading day an alert's link names, from `/summary/YYYY-MM-DD`. */
export function summaryDayOf(href: string | undefined): string | null {
  const match = href === undefined ? null : /^\/summary\/(\d{4}-\d{2}-\d{2})$/.exec(href);
  return match ? match[1]! : null;
}
