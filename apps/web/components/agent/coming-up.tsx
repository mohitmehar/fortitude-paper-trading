import Link from 'next/link';

import { CARD, Tag } from './bits';
import type { ComingUpRow } from '../../lib/agent-calendar';

/**
 * S22's "Coming up": the curated calendar filtered to his mandate, soonest
 * first, each row opening the agent's latest card for that event.
 *
 * Left out, because nothing sends them to the web app: the design's card times
 * ("Cards: Tue 7:00 pm and Wed 5:00 pm", which are the agent's own config), the
 * quiet-hours line, and the check-loop timings. The newest "no action" check
 * from the feed stands in for the loop, with the server's own time.
 */
export function ComingUp({
  rows,
  calendarRead,
  lastCheck,
}: {
  rows: readonly ComingUpRow[];
  /** False when `GET /v1/calendar` could not be read, so the screen says so. */
  calendarRead: boolean;
  /** The newest "no action" row: its sentence and its time. */
  lastCheck?: { text: string; at: string; count?: number };
}) {
  return (
    <section id="agent-events" aria-labelledby="events-h" className={CARD}>
      <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2.5">
        <h2 id="events-h" className="text-xl font-bold">
          Coming up
        </h2>
        <span className="text-fg-3 text-[13px]">Times in IST</span>
      </div>

      {!calendarRead ? (
        <p className="text-fg-2 py-2 text-sm">
          The calendar could not be read just now, so nothing is listed. The agent still reads it.
        </p>
      ) : rows.length === 0 ? (
        <p className="text-fg-2 py-2 text-sm">
          Nothing on the calendar for the events and markets you picked, in the next two weeks.
        </p>
      ) : (
        <ul className="m-0 list-none p-0">
          {rows.map((row, index) => {
            const body = (
              <>
                <span
                  className={`row-span-2 rounded-[14px] py-1.5 text-center leading-[1.1] sm:row-span-1 ${
                    index === 0 && !row.afterMandateEnds
                      ? 'bg-kisa-soft text-kisa-deep'
                      : 'bg-paper-2'
                  }`}
                >
                  <span className="text-fg-3 block text-[11px] font-semibold uppercase">
                    {row.weekday}
                  </span>
                  <b className="money block text-xl">{row.day}</b>
                </span>
                <span className="min-w-0">
                  <span className="block font-semibold">
                    {row.title} · <span className="num">{row.time}</span>
                  </span>
                  {row.afterMandateEnds ? (
                    <span className="text-fg-3 block text-[13px]">
                      {row.date} · after your mandate ends, unless you sign again
                    </span>
                  ) : null}
                  <span className="mt-1.5 flex flex-wrap gap-1.5">
                    {row.markets.map((m) => (
                      <Tag key={m}>{m}</Tag>
                    ))}
                  </span>
                </span>
                <span
                  className={`col-start-2 whitespace-nowrap text-[13px] font-semibold sm:col-start-auto ${
                    row.afterMandateEnds ? 'text-fg-3' : 'text-link'
                  }`}
                >
                  {row.afterMandateEnds ? 'Not yet' : 'Open card →'}
                </span>
              </>
            );
            const cls =
              'border-line grid grid-cols-[46px_minmax(0,1fr)] items-center gap-x-3.5 gap-y-1 border-b px-0.5 py-3.5 last:border-b-0 sm:grid-cols-[54px_minmax(0,1fr)_auto]';
            return (
              <li key={row.id}>
                {row.afterMandateEnds ? (
                  <div className={cls}>{body}</div>
                ) : (
                  <Link href={`/agent/events/${row.id}`} className={`${cls} hover:bg-hover`}>
                    {body}
                  </Link>
                )}
              </li>
            );
          })}
        </ul>
      )}

      <div className="rounded-section bg-high mt-3 px-4 py-3.5 text-sm">
        <p>
          <span
            aria-hidden="true"
            className="bg-kisa mr-1.5 inline-block size-2 rounded-full shadow-[0_0_0_3px_var(--color-kisa-glow)]"
          />
          <b>Between events it keeps checking.</b>{' '}
          {lastCheck === undefined ? null : (
            <span className="text-fg-2">
              Latest: {lastCheck.text} <span className="num">({lastCheck.at})</span>
            </span>
          )}
        </p>
        <p className="text-fg-2 mt-2.5 flex flex-wrap items-center gap-1.5 text-xs font-semibold">
          {['Day before', '2 hours before', 'The release', 'Checks between events'].map(
            (step, i) => (
              <span key={step} className="flex items-center gap-1.5">
                {i === 0 ? null : (
                  <i aria-hidden="true" className="text-fg-3 not-italic">
                    →
                  </i>
                )}
                <span className="border-line bg-raised rounded-full border px-2.5 py-1">
                  {step}
                </span>
              </span>
            ),
          )}
        </p>
      </div>
    </section>
  );
}
