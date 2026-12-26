'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useMemo, useState } from 'react';

import { Badge, CARD, Label, Segmented } from './bits';
import { ComingUp } from './coming-up';
import { CurrentMandate } from './current-mandate';
import { FeedRows, keepRow, type FeedFilter } from './feed-rows';
import { MandateForm, type MandateSignedResult } from './mandate-form';
import { comingUp } from '../../lib/agent-calendar';
import type { CalendarEventWire } from '../../lib/calendar';
import type { ActivityResponse, MandateDefaults } from '../../lib/wire/agent';
import { ShowMeAround, useFirstVisitTour, useKisa, type KisaTourStep } from '../kisa';
import { ClarityPrompt } from '../trust/clarity-prompt';

/**
 * S22, the event agent, as the design's two views: "While it runs" (what is
 * coming up, what it did, the mandate in force) and "Switch it on" (what it
 * watches and the mandate to sign).
 *
 * Opens on "Switch it on" until he has a mandate in force, because "While it
 * runs" has nothing to show before that. Signing for real refreshes the page,
 * so the mandate card is the server's version, never one this screen assumed.
 *
 * Left out, because no endpoint sends them: the design's event nudge (which
 * needs the next event against his open trades), the "Paper run" counts and the
 * scorecard against simply holding.
 */

const VIEWS = [
  { id: 'run', label: 'While it runs' },
  { id: 'setup', label: 'Switch it on' },
] as const;
type View = (typeof VIEWS)[number]['id'];

const TOUR: readonly KisaTourStep[] = [
  {
    el: '#agent-promise',
    text: (
      <>
        The one thing to remember. The agent writes ideas. <b>Only your slide places a trade.</b>
      </>
    ),
  },
  {
    el: '#agent-events',
    text: 'Before each of these it writes a card: what could happen, and what it does to your trades in rupees. Tap one to see it.',
  },
  {
    el: '#agent-feed',
    text: 'Everything it did, including what got blocked and why. “No action” shows up a lot, and that is fine.',
  },
  {
    el: '#agent-mandate',
    text: 'Your mandate: what it may touch, and for how long. Any change needs your signature again.',
  },
  {
    el: '#agent-watch',
    text: 'To switch it on, pick the events and markets, confirm the limits in amber, and sign with the slide.',
  },
];

export function AgentView({
  defaults,
  feed,
  events,
  calendarRead,
  live,
  nowIso,
}: {
  defaults: MandateDefaults;
  feed: ActivityResponse | null;
  events: readonly CalendarEventWire[];
  calendarRead: boolean;
  live: boolean;
  /** The server's clock at render, so nothing here reads time while rendering. */
  nowIso: string;
}) {
  const router = useRouter();
  const kisa = useKisa();
  const now = useMemo(() => new Date(nowIso), [nowIso]);
  const current = defaults.current ?? null;
  const [view, setView] = useState<View>(current === null ? 'setup' : 'run');
  const [filter, setFilter] = useState<FeedFilter>('all');
  const [signed, setSigned] = useState<MandateSignedResult | null>(null);

  // The tour walks the running view, then turns to the sign-up side for its last stop.
  const steps = useMemo(
    () =>
      TOUR.map((step, index) => (index === 3 ? { ...step, then: () => setView('setup') } : step)),
    [],
  );
  useFirstVisitTour('agent', steps);

  const upcoming = useMemo(
    () => (current === null ? [] : comingUp(events, current, now)),
    [events, current, now],
  );
  const lastCheck = feed?.rows.find((row) => row.kind === 'noop');
  const rows = (feed?.rows ?? []).filter((row) => keepRow(filter, row)).slice(0, 8);

  function done(result: MandateSignedResult) {
    setSigned(result);
    if (result.live) {
      setView('run');
      router.refresh();
      kisa.point('#agent-mandate', result.message, { yes: 'Good', noSpot: true });
    }
  }

  return (
    <>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <Segmented label="Agent view" value={view} options={VIEWS} onChange={setView} />
        <ShowMeAround steps={steps} />
      </div>

      {signed !== null && !signed.live ? (
        <div role="status" className={`${CARD} mt-5`}>
          <p className="font-semibold">
            Demo screen: nothing is connected, so no agent was started.
          </p>
          <p className="text-fg-2 mt-1 text-sm">
            For real, it would now watch your picks for {defaults.expiryDays} days and bring you
            every trade to confirm.
          </p>
        </div>
      ) : null}
      {signed !== null && signed.live ? (
        <div className="mt-5 flex flex-col gap-3">
          <div
            role="status"
            className="rounded-section border-protected-line bg-protected-bg border px-4 py-3"
          >
            <p className="text-up font-semibold">{signed.message}</p>
            <p className="text-fg-2 mt-1 text-sm">
              Mandate version <span className="num">{signed.version}</span>. It brings you every
              trade to confirm.
            </p>
          </div>
          <ClarityPrompt mode="agent" />
        </div>
      ) : null}

      {view === 'setup' ? (
        <MandateForm defaults={defaults} live={live} events={events} now={now} onSigned={done} />
      ) : (
        <div className="mt-5 grid items-start gap-[22px] lg:grid-cols-[minmax(0,1.35fr)_minmax(0,1fr)]">
          <div className="flex min-w-0 flex-col gap-[18px]">
            {current === null ? (
              <section className={CARD}>
                <h2 className="text-xl font-bold">Not switched on yet</h2>
                <p className="text-fg-2 mt-1 text-sm">
                  Until you sign a mandate it watches nothing and writes no cards.
                </p>
                <button
                  type="button"
                  onClick={() => setView('setup')}
                  className="rounded-control bg-accent hover:bg-accent-deep mt-4 min-h-11 px-5 text-sm font-semibold text-white"
                >
                  Switch it on
                </button>
              </section>
            ) : (
              <ComingUp
                rows={upcoming}
                calendarRead={calendarRead}
                lastCheck={
                  lastCheck === undefined
                    ? undefined
                    : { text: lastCheck.text, at: lastCheck.at, count: lastCheck.count }
                }
              />
            )}

            <section id="agent-feed" aria-labelledby="feed-h" className={CARD}>
              <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2.5">
                <h2 id="feed-h" className="text-xl font-bold">
                  What it did
                </h2>
                <Link
                  href="/agent/activity"
                  className="text-link hover:text-link-hover text-[13px] font-semibold"
                >
                  Everything it has done →
                </Link>
              </div>
              {feed === null ? (
                <p className="text-fg-2 text-sm">The feed could not be read just now.</p>
              ) : (
                <>
                  <div
                    role="group"
                    aria-label="Filter"
                    className="mb-1.5 mt-1 flex flex-wrap gap-1.5"
                  >
                    {feed.filters.map((option) => (
                      <button
                        key={option.id}
                        type="button"
                        aria-pressed={filter === option.id}
                        onClick={() => setFilter(option.id)}
                        className={`min-h-11 rounded-full border px-[13px] text-[13px] font-medium ${
                          filter === option.id
                            ? 'border-fg bg-fg text-white'
                            : 'border-line-strong bg-raised text-fg-2 hover:text-fg'
                        }`}
                      >
                        {option.label}
                      </button>
                    ))}
                  </div>
                  <FeedRows rows={rows} emptyNote={feed.emptyNote} />
                </>
              )}
            </section>
          </div>

          <div className="flex min-w-0 flex-col gap-[18px] lg:sticky lg:top-24">
            {current === null ? null : (
              <CurrentMandate
                mandate={defaults}
                current={current}
                now={now}
                onChange={() => setView('setup')}
              />
            )}
            <section aria-labelledby="paper-h" className={CARD}>
              <div className="flex items-center justify-between gap-2">
                <Label>Paper run</Label>
                <Badge>Not real money</Badge>
              </div>
              <h3 id="paper-h" className="mt-2 text-lg font-bold">
                You confirm each one. Always.
              </h3>
              <p className="text-fg-2 mt-2 text-sm">{defaults.approvalNote}</p>
            </section>
          </div>
        </div>
      )}
    </>
  );
}
