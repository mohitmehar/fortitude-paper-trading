import { unstable_rethrow } from 'next/navigation';
import { ApiState } from '@/components/api-state';
import { ScreenTitle } from '@/components/screen-title';
import { AlertsCentre } from '@/components/trust/alerts-centre';
import { ScreenHead, HeadTag } from '@/components/trust/screen-head';
import { DaySummaryCard, summaryDayOf } from '@/components/trust/day-summary';
import { getAlerts, getSettingsScreen, getSummary } from '@/lib/api/server';
import { DEFAULT_QUIET_HOURS, type AlertFilter, type QuietHours } from '@/lib/wire/trust';

export const metadata = { title: 'Alerts · Fortitude' };

export const instant = false;

/** The design's tour, minus the steps for parts with no data here. */
const TOUR = [
  {
    el: '[aria-label="Daily summary"]',
    text: 'Every morning you get yesterday in rupees: what closed, and what is still open.',
  },
  {
    el: '[aria-label="Alerts"]',
    text: 'Blue means it needs you. Tap it and you land on the exact trade. It is placed only when you slide.',
  },
  {
    el: 'nav[aria-label="Filter"]',
    text: 'Narrow it down: what needs you, your trades, your limits, the system, or what you missed.',
  },
  {
    el: '#quiet',
    text: 'Quiet hours keep nights calm. Stops, limits and anything urgent still come through.',
  },
] as const;

const FILTERS = ['all', 'needs_action', 'missed', 'trades', 'limits', 'system'] as const;

/**
 * S29–S30, the alerts centre (N1, N2), drawn as docs/design/kisa/alerts.html.
 * The bell in the top bar comes here; `/activity` redirects here.
 *
 * **The three tabs are not a query.** `GET /v1/alerts` takes a `limit` and
 * nothing else (section 10), so the page asks once for a page size that covers
 * the tabs and `AlertsCentre` shows the subset.
 *
 * Quiet hours live on `/v1/me/settings`, and the latest daily summary (C3) on
 * `/v1/summary/{day}`, the day the newest summary alert names. Both are lesser
 * reads: if either fails the alerts still render, with the default quiet window
 * (N2: 23:00 to 07:00) and without the summary card.
 *
 * Every push lands here or on the exact card, so this page reads only: it
 * opens things, and approves nothing (rule 15).
 */
export default async function AlertsPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const query = await searchParams;
  const asked = typeof query.filter === 'string' ? query.filter : 'all';
  const filter: AlertFilter = (FILTERS as readonly string[]).includes(asked)
    ? (asked as AlertFilter)
    : 'all';

  // 200 is the api's own ceiling on `limit`, and the most the three tabs can
  // need: a tab that filters rows it was never sent would undercount.
  const [alerts, quietHours] = await Promise.allSettled([getAlerts(200), getSettingsScreen()]);

  if (alerts.status === 'rejected') {
    unstable_rethrow(alerts.reason);
    return (
      <>
        <ScreenTitle title="Alerts" />
        <ApiState error={alerts.reason} />
      </>
    );
  }

  const window: QuietHours =
    quietHours.status === 'fulfilled'
      ? (quietHours.value.me.quietHours ?? DEFAULT_QUIET_HOURS)
      : DEFAULT_QUIET_HOURS;

  // Rows arrive newest first, so the first summary row is the latest one.
  const day = alerts.value.rows
    .filter((row) => row.kind === 'daily_summary')
    .map((row) => summaryDayOf(row.href))
    .find((d) => d !== null);
  const summary =
    day === undefined
      ? null
      : await getSummary(day).then(
          (value) => value,
          () => null,
        );

  return (
    <>
      <ScreenHead
        face
        label="Alerts"
        title="What happened, and what needs you"
        tags={<HeadTag>Paper · Not real money</HeadTag>}
        tourKey="alerts"
        tour={TOUR}
      />
      <div className="mb-6">
        {summary === null ? (
          <section
            aria-label="Daily summary"
            className="rounded-card border-line-strong bg-raised shadow-card border p-5"
          >
            <span className="text-fg-3 text-xs font-semibold uppercase tracking-[0.06em]">
              Daily summary
            </span>
            <p className="text-fg-2 mt-1.5 text-sm">
              Nothing to sum up yet. Once a day has trades in it, you get what closed and what is
              still open, in rupees, right here.
            </p>
          </section>
        ) : (
          <DaySummaryCard summary={summary} />
        )}
      </div>
      <AlertsCentre data={alerts.value} quietHours={window} filter={filter} />
    </>
  );
}
