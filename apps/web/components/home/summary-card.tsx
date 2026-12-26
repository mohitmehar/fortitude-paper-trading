import { unstable_rethrow } from 'next/navigation';
import Link from 'next/link';

import { MoneyText, cn } from '@fortitude/ui';

import { CARD, LABEL } from '@/components/onboarding/styles';
import { getHomeSummary, type HomeSummary } from '@/lib/api/home';

/**
 * The latest daily summary (C3), as `fortitude_api.summary` built and stored
 * it: every figure is the api's, in paise. Which day comes from the newest
 * `daily_summary` alert, so home asks for a summary that exists rather than
 * guessing a date and drawing a 404.
 *
 * A day with no trades, nothing open and no alerts gets no summary at all;
 * this card then says when the first one will come, and invents nothing.
 */

const WAY: Readonly<Record<string, string>> = {
  buy: 'up',
  long: 'up',
  sell: 'down',
  short: 'down',
};

function dayLabel(isoDay: string): string {
  const [y, m, d] = isoDay.split('-').map((n) => Number.parseInt(n, 10));
  return new Intl.DateTimeFormat('en-IN', {
    weekday: 'short',
    day: 'numeric',
    month: 'short',
    timeZone: 'UTC',
  }).format(new Date(Date.UTC(y, m - 1, d)));
}

export function SummaryFrame({ children, day }: { children: React.ReactNode; day?: string }) {
  return (
    <section id="summary" aria-label="Your daily summary" className={cn(CARD, 'min-w-0')}>
      <div className="flex items-center justify-between gap-3">
        <h2 className={LABEL}>Your daily summary</h2>
        {day ? <span className="text-fg-3 text-xs">8 pm · for {dayLabel(day)}</span> : null}
      </div>
      {children}
    </section>
  );
}

export function NoSummaryYet() {
  return (
    <SummaryFrame>
      <p className="text-fg-2 mt-3 text-sm">
        Your first summary arrives at 8 pm on a day you trade: what closed, what’s still open, in
        rupees. What happened, never a tip.
      </p>
    </SummaryFrame>
  );
}

export async function SummaryCard({ day }: { day: string }) {
  let summary: HomeSummary;
  try {
    summary = await getHomeSummary(day);
  } catch (error) {
    unstable_rethrow(error);
    return (
      <SummaryFrame day={day}>
        <p className="text-fg-2 mt-3 text-sm">The summary could not be read just now.</p>
      </SummaryFrame>
    );
  }
  const net = BigInt(summary.netPaise);
  return (
    <SummaryFrame day={summary.tradingDay}>
      <div className="mt-2.5 flex flex-wrap items-baseline gap-2.5">
        <MoneyText
          paise={net}
          whole
          signed
          size="lg"
          tone={net > 0n ? 'up' : net < 0n ? 'down' : 'default'}
        />
        <span className="text-fg-2 text-sm">
          {summary.closedCount} closed · {summary.openCount} still open · Paper
        </span>
      </div>
      {summary.trades.length > 0 || summary.open.length > 0 ? (
        <ul className="mt-2.5" aria-label="That day’s trades">
          {summary.trades.slice(0, 4).map((t) => {
            const n = BigInt(t.netPaise);
            return (
              <li
                key={t.orderId}
                className="border-line grid grid-cols-[1fr_auto] gap-2.5 border-b border-dashed py-[7px] text-sm last:border-b-0"
              >
                <span>
                  {t.instrument}, {WAY[t.direction] ?? t.direction} · closed
                </span>
                <MoneyText
                  paise={n}
                  whole
                  signed
                  tone={n > 0n ? 'up' : n < 0n ? 'down' : 'default'}
                  className="font-display font-bold"
                />
              </li>
            );
          })}
          {summary.open.slice(0, Math.max(0, 4 - summary.trades.length)).map((p, i) => (
            <li
              key={`open-${p.instrument}-${i}`}
              className="border-line grid grid-cols-[1fr_auto] gap-2.5 border-b border-dashed py-[7px] text-sm last:border-b-0"
            >
              <span>
                {p.instrument}, {WAY[p.side] ?? p.side} ·{' '}
                {p.protected ? 'stop in place' : 'no stop'}
              </span>
              <b className="font-display text-fg-3">still open</b>
            </li>
          ))}
        </ul>
      ) : null}
      {summary.openCount > 0 ? (
        <p className="text-fg-2 mt-2.5 text-xs">
          {summary.unprotectedCount === 0
            ? 'Everything still open had a stop.'
            : `${summary.unprotectedCount} still open without a stop.`}
          {summary.stopouts > 0 ? ` ${summary.stopouts} closed at the stop, as planned.` : ''}
        </p>
      ) : null}
      <Link
        href="/activity"
        className="text-link hover:text-link-hover mt-2 inline-flex min-h-11 items-center text-sm font-semibold"
      >
        See your alerts
      </Link>
    </SummaryFrame>
  );
}
