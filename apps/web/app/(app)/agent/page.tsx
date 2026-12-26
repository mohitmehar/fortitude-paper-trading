import Link from 'next/link';
import { connection } from 'next/server';

import { KisaFace } from '@fortitude/ui';

import { AgentView } from '@/components/agent/agent-view';
import { Badge, Label } from '@/components/agent/bits';
import { AgentComingSoon } from '@/components/agent/coming-soon';
import { ApiState } from '@/components/api-state';
import { DemoBadge } from '@/components/demo-notice';
import { AGENT_OPEN } from '@/lib/agent-open';
import { getAgentActivity, getAgentMandate, getCalendar } from '@/lib/api/server';
import type { CalendarAnswer } from '@/lib/calendar';
import { activity, demoCalendar, demoCurrent, mandateDefaults } from '@/lib/fixtures/agent';
import { fixturesOn } from '@/lib/server/origin';
import type { ActivityResponse, MandateDefaults } from '@/lib/wire/agent';

export const metadata = { title: 'Event agent · Fortitude' };

/** Reads his mandate, his feed and the calendar, so it renders at request time. */
export const instant = false;

/**
 * S22: the event agent — what is coming up, what it did and the mandate in
 * force (A5), and switching it on or signing again (A1, A2).
 *
 * Reads `GET /v1/agent/mandate`, `GET /v1/agent/activity` and `GET /v1/calendar`
 * (filtered on the screen to the mandate's kinds and markets); signing posts
 * `POST /v1/agent/mandate`. Under `FORTITUDE_FIXTURES=1` an invented mandate,
 * feed and calendar are drawn instead, with a badge, and the slide signs
 * nothing.
 *
 * While `AGENT_OPEN` is false the real screen reads none of that: it says
 * "Coming soon" and offers no switch. The stand-in screen still draws it all.
 *
 * A failed feed or calendar read is said on its own card; only a failed
 * mandate read takes the screen, because every other card hangs off it.
 */
export default async function AgentPage() {
  const demo = fixturesOn();
  const open = demo || AGENT_OPEN;
  // Request time, on purpose: "days left" and "coming up" are about now.
  await connection();
  const now = new Date();

  let mandate: { ok: true; value: MandateDefaults } | { ok: false; error: unknown } | null = null;
  let feed: ActivityResponse | null = null;
  let calendar: CalendarAnswer | null = null;
  if (demo) {
    mandate = { ok: true, value: { ...mandateDefaults(), current: demoCurrent(now) } };
    feed = activity(null);
    calendar = demoCalendar(now);
  } else if (open) {
    const [m, f, c] = await Promise.allSettled([
      getAgentMandate(),
      getAgentActivity('all'),
      getCalendar(),
    ]);
    mandate =
      m.status === 'fulfilled' ? { ok: true, value: m.value } : { ok: false, error: m.reason };
    feed = f.status === 'fulfilled' ? f.value : null;
    calendar = c.status === 'fulfilled' ? c.value : null;
  }

  return (
    <>
      <nav aria-label="Breadcrumb" className="mb-2 text-sm font-semibold">
        <Link href="/automate" className="text-fg-2 hover:text-fg">
          ← Automate
        </Link>
      </nav>

      <section className="mt-3.5 grid items-end gap-[22px] lg:grid-cols-[1.3fr_1fr]">
        <div>
          <div className="flex items-center gap-2">
            <Label>Event agent</Label>
            <Badge>{open ? 'Paper' : 'Coming soon'}</Badge>
          </div>
          <h1 className="mt-2 text-[30px] font-bold leading-[1.08] sm:text-[40px]">
            {open
              ? 'It watches the calendar. You make every call.'
              : 'It will watch the calendar. You make every call.'}
          </h1>
          <p className="text-fg-2 mt-3 max-w-[620px] text-[17px]">
            Before US inflation figures, oil stock reports, rate decisions and company results, it{' '}
            {open ? 'writes' : 'will write'} you a card: what could happen, what it would do to your
            trades in rupees, and one proposal. A trade, a hedge, or nothing.
          </p>
        </div>
        <section
          id="agent-promise"
          aria-label="What the agent can do"
          className="rounded-card bg-raised flex items-center gap-3.5 border border-[#cdeedb] px-[18px] py-4 shadow-[0_6px_20px_rgba(31,191,106,0.1)]"
        >
          <KisaFace size={44} className="shrink-0" />
          <div>
            <p className="text-lg font-bold leading-snug tracking-[-0.01em]">
              The agent proposes. Only your slide places a trade.
            </p>
            <p className="text-fg-2 mt-1 text-[13px]">
              It has no button that places orders. Every rupee on its cards is worked out by our
              code, not by the AI.
            </p>
          </div>
        </section>
      </section>

      {demo ? <DemoBadge className="mt-5" /> : null}

      <div className="mt-[22px]">
        {mandate === null ? (
          <AgentComingSoon />
        ) : mandate.ok ? (
          <AgentView
            defaults={mandate.value}
            feed={feed}
            events={calendar?.events ?? []}
            calendarRead={calendar !== null}
            live={!demo}
            nowIso={now.toISOString()}
          />
        ) : (
          <ApiState error={mandate.error} />
        )}
      </div>
    </>
  );
}
