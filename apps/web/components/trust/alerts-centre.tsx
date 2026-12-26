import Link from 'next/link';

import { Callout, KisaFace } from '@fortitude/ui';

import { plainAlertBody, plainAlertTitle, plainHeldNote } from '../../lib/alert-words';
import { QuietHoursControl } from './quiet-hours';
import {
  matchesFilter,
  missed,
  needsAction,
  type AlertFilter,
  type AlertRow,
  type AlertsResponse,
  type QuietHours,
} from '../../lib/wire/trust';

/**
 * S29–S30, the alerts centre (N1, N2), drawn as docs/design/kisa/alerts.html.
 *
 * Newest first, unread marked, grouped by day, with three tabs: all, the ones
 * that need him, and the ones he missed.
 *
 * **The tabs are a view, not a query.** `GET /v1/alerts` has no `filter`
 * parameter (module-4.md section 10), and it should not: "needs you" and
 * "missed" are both read off two columns the row already carries - its `kind`
 * and the api's own `held` - so the server would be answering a question the
 * screen can already answer about rows in front of it. The counts beside each
 * tab come from the same rows, so a tab can never disagree with its list.
 *
 * **Tapping an alert opens the exact card or screen; it never approves
 * anything** (rule 15). A row opens through `/alerts/{id}`, which asks the api
 * to mark it read and then goes where the alert points. The mandate-renewal row
 * has no link at all: signing happens where he navigates to it, which is the
 * agent screen. Links here never prefetch, because opening one is a write.
 *
 * The design's Trades / Limits / System chips are a view too, by `kind`
 * (`alertGroup`). Its "two cards went unanswered" note is left out: it needs a
 * habit read that has no endpoint.
 */

const TABS: { id: AlertFilter; label: string }[] = [
  { id: 'all', label: 'All' },
  { id: 'needs_action', label: 'Needs you' },
  { id: 'trades', label: 'Trades' },
  { id: 'limits', label: 'Limits' },
  { id: 'system', label: 'System' },
  { id: 'missed', label: 'Missed' },
];

type Icon = { glyph: string; className: string; label: string };

/** The design's icon tile per alert kind. Decoration only; the title says what it is. */
function icon(row: AlertRow): Icon {
  if (needsAction(row))
    return { glyph: '!', className: 'bg-info-bg text-link', label: 'Needs you' };
  switch (row.kind) {
    case 'limit_or_guard_hit':
    case 'mandate_expiring':
      return { glyph: '✕', className: 'bg-risk-band text-down', label: 'Limits' };
    case 'price_feed_down':
      return { glyph: '⏸', className: 'bg-paper-2 text-fg-2', label: 'System' };
    case 'order_filled':
      return { glyph: '✓', className: 'bg-protected-bg text-up', label: 'Trades' };
    case 'daily_summary':
      return { glyph: '☼', className: 'bg-kisa-soft text-kisa-deep', label: 'Summary' };
    case 'strategy_exit':
    case 'stop_or_target_hit':
    case 'stop_filled_worse':
    case 'forced_close':
    case 'margin_low':
      return { glyph: '◆', className: 'bg-warn-bg text-amber', label: 'Trades' };
    default:
      return { glyph: '✓', className: 'bg-protected-bg text-up', label: 'Trades' };
  }
}

const IST_DAY = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata',
  day: 'numeric',
  month: 'short',
});
const IST_TIME = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata',
  hour: 'numeric',
  minute: '2-digit',
});

/**
 * The api sends `at` as an ISO time; this shows it on the IST clock. Anything
 * that is not a time is shown as it came (the fixture build words its own).
 */
function when(at: string, today: string): { day: string | null; time: string } {
  if (!/^\d{4}-\d{2}-\d{2}T/.test(at)) return { day: null, time: at };
  const d = new Date(at);
  if (!Number.isFinite(d.getTime())) return { day: null, time: at };
  const day = IST_DAY.format(d);
  return { day: day === today ? `Today · ${day}` : day, time: IST_TIME.format(d) };
}

export function alertHref(row: AlertRow): string | undefined {
  return row.href === undefined ? undefined : `/alerts/${encodeURIComponent(row.id)}`;
}

function AlertItem({ row, time }: { row: AlertRow; time: string }) {
  const ic = icon(row);
  const href = alertHref(row);
  const needs = needsAction(row);
  const body = (
    <>
      <span
        aria-hidden="true"
        className={`grid size-10 place-items-center rounded-xl text-base font-bold ${ic.className}`}
      >
        {ic.glyph}
      </span>
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2">
          {row.read ? null : (
            <span
              aria-label="Unread"
              role="img"
              className="bg-amber-strong size-2 shrink-0 rounded-full"
            />
          )}
          <h3 className="text-[15px] font-semibold leading-snug">{plainAlertTitle(row.title)}</h3>
        </div>
        <p className="text-fg-2 mt-0.5 text-[13.5px]">{plainAlertBody(row.body)}</p>
        {needs || missed(row) || row.held || row.severity === 'critical' ? (
          <div className="mt-2 flex flex-wrap gap-1.5">
            {needs ? (
              <span className="bg-info-bg text-link rounded-full px-2.5 py-0.5 text-xs font-semibold">
                Needs you
              </span>
            ) : null}
            {missed(row) ? (
              <span className="bg-warn-bg text-amber rounded-full px-2.5 py-0.5 text-xs font-semibold">
                Missed
              </span>
            ) : null}
            {row.held && !missed(row) ? (
              <span className="bg-paper-2 text-fg-2 rounded-full px-2.5 py-0.5 text-xs font-semibold">
                Quiet hours
              </span>
            ) : null}
            {row.severity === 'critical' ? (
              <span className="bg-fg rounded-full px-2.5 py-0.5 text-xs font-semibold text-white">
                Comes through quiet hours
              </span>
            ) : null}
          </div>
        ) : null}
        {href === undefined ? null : (
          <span className="text-link mt-1.5 block text-[13px] font-semibold">Open it →</span>
        )}
      </div>
      <span className="num text-fg-3 col-start-2 text-xs sm:col-start-auto sm:whitespace-nowrap sm:text-right">
        {time}
      </span>
    </>
  );
  const shape = `grid grid-cols-[36px_1fr] gap-3.5 rounded-kisa border px-4 py-3.5 sm:grid-cols-[40px_1fr_auto] ${
    needs
      ? 'border-go bg-raised shadow-[0_0_0_3px_rgba(43,89,255,0.12)]'
      : row.read
        ? 'border-line bg-transparent'
        : 'border-line bg-raised'
  }`;
  return (
    <li>
      {href === undefined ? (
        <div className={shape}>{body}</div>
      ) : (
        <Link
          href={href}
          prefetch={false}
          className={`${shape} hover:shadow-card transition-[transform,box-shadow] hover:-translate-y-px`}
        >
          {body}
        </Link>
      )}
    </li>
  );
}

export function AlertsCentre({
  data,
  quietHours,
  filter,
  today = IST_DAY.format(new Date()),
}: {
  data: AlertsResponse;
  quietHours: QuietHours;
  filter: AlertFilter;
  /** Today on the IST clock, as `IST_DAY` formats it; a prop so a test can pin it. */
  today?: string;
}) {
  const shown = data.rows.filter((row) => matchesFilter(row, filter));

  // Rows arrive newest first; a header goes in wherever the IST day changes.
  const groups: { day: string | null; rows: { row: AlertRow; time: string }[] }[] = [];
  for (const row of shown) {
    const w = when(row.at, today);
    const last = groups[groups.length - 1];
    if (last && last.day === w.day) last.rows.push({ row, time: w.time });
    else groups.push({ day: w.day, rows: [{ row, time: w.time }] });
  }

  return (
    <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)]">
      <div className="flex min-w-0 flex-col gap-4">
        {data.paused ? (
          <Callout tone="warning" icon="clock">
            Trading is paused by Fortitude. Your stops are still in place.
          </Callout>
        ) : null}

        {data.heldNote === undefined ? null : (
          <Callout tone="warning" icon="clock">
            {plainHeldNote(data.heldNote)} Quiet hours were on, so nothing sounded.
          </Callout>
        )}

        <nav aria-label="Filter" className="flex flex-wrap gap-2">
          {TABS.map((tab) => {
            const count = data.rows.filter((row) => matchesFilter(row, tab.id)).length;
            const on = filter === tab.id;
            return (
              <Link
                key={tab.id}
                href={tab.id === 'all' ? '/alerts' : `/alerts?filter=${tab.id}`}
                aria-current={on ? 'true' : undefined}
                className={`inline-flex min-h-11 items-center rounded-full border px-4 text-sm font-semibold ${
                  on
                    ? 'border-fg bg-fg text-white'
                    : 'border-line-faint bg-raised text-fg-2 hover:text-fg'
                }`}
              >
                {tab.label}{' '}
                <span className={`num ml-1.5 ${on ? 'text-white/80' : 'text-fg-3'}`}>{count}</span>
              </Link>
            );
          })}
        </nav>

        {shown.length === 0 ? (
          <div className="rounded-kisa border-line bg-raised text-fg-2 flex items-center gap-3 border px-4 py-5 text-sm">
            <KisaFace size={32} className="shrink-0" />
            <p>
              {filter === 'all'
                ? 'Nothing here yet. Fills, stops, limits and anything that needs you will show up here, newest first.'
                : 'Nothing here. Try All to see everything.'}
            </p>
          </div>
        ) : (
          <ul aria-label="Alerts" className="flex flex-col gap-2">
            {groups.map((group, gi) => [
              group.day === null ? null : (
                <li
                  key={`day-${gi}`}
                  aria-hidden="true"
                  className="text-fg-3 mb-1 mt-3 text-xs font-semibold uppercase tracking-[0.06em] first:mt-0"
                >
                  {group.day}
                </li>
              ),
              ...group.rows.map(({ row, time }) => (
                <AlertItem key={row.id} row={row} time={time} />
              )),
            ])}
          </ul>
        )}
      </div>

      <aside id="quiet" className="min-w-0 lg:sticky lg:top-24">
        <QuietHoursControl initial={quietHours} />
        <div className="rounded-kisa border-line bg-raised mt-4 border px-4 py-3.5 text-sm">
          <p className="font-semibold">On this phone</p>
          <p className="text-fg-2 mt-0.5 text-[13.5px]">
            Alerts that need you can reach this phone. Set that up in Settings.
          </p>
          <Link
            href="/settings"
            className="text-link hover:text-link-hover mt-1.5 inline-flex min-h-11 items-center text-[13px] font-semibold"
          >
            Open Settings →
          </Link>
        </div>
      </aside>
    </div>
  );
}
