import Link from 'next/link';
import { notFound, unstable_rethrow } from 'next/navigation';

import { Badge, Label } from '@/components/agent/bits';
import { EventCardView } from '@/components/agent/event-card-view';
import { ApiState } from '@/components/api-state';
import { DemoBadge } from '@/components/demo-notice';
import { ScreenTour } from '@/components/marketplace/screen-tour';
import { getAgentEvent } from '@/lib/api/server';
import { ApiError } from '@/lib/api/transport';
import { eventCard } from '@/lib/fixtures/agent';
import { fixturesOn } from '@/lib/server/origin';
import type { EventCardResponse } from '@/lib/wire/agent';

export const metadata = { title: 'Event card · Fortitude' };

export const instant = false;

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

const TOUR = [
  {
    el: '#event-outcomes',
    text: 'Ways it could go, with what each would do to your trades in rupees. No odds: nobody knows which one happens.',
  },
  {
    el: '#event-proposal',
    text: 'The agent’s suggestion. Its words are amber until you confirm them, and only your slide places it.',
  },
];

/**
 * S23, one event card and the agent's proposal (A3), from
 * `GET /v1/agent/events/{id}`. Under `FORTITUDE_FIXTURES=1` the invented card
 * is drawn instead, with a badge.
 *
 * An id that is not a UUID, or one the api does not know for him, is a plain
 * not-found: the api scopes the read to his own events.
 */
export default async function EventCardPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const demo = fixturesOn();

  let event: EventCardResponse;
  if (demo) {
    const found = eventCard(id);
    if (found === undefined) notFound();
    event = found;
  } else {
    if (!UUID.test(id)) notFound();
    try {
      event = await getAgentEvent(id);
    } catch (error) {
      unstable_rethrow(error);
      // A calendar event the agent has not written a card for yet answers 404
      // too, so the page says that plainly rather than "not found".
      if (error instanceof ApiError && error.status === 404) return <NoCardYet />;
      return (
        <>
          <h1 className="text-[28px] font-bold">Event card</h1>
          <ApiState error={error} />
        </>
      );
    }
  }

  return (
    <>
      <nav aria-label="Breadcrumb" className="mb-2 text-sm font-semibold">
        <Link href="/agent" className="text-fg-2 hover:text-fg">
          ← Event agent
        </Link>
      </nav>
      <section className="mb-5 mt-3.5 flex flex-wrap items-end justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <Label>Event card</Label>
            <Badge>Paper</Badge>
          </div>
          <h1 className="mt-2 text-[28px] font-bold leading-[1.1] sm:text-[36px]">{event.name}</h1>
          <p className="text-fg-2 mt-1.5 text-[15px]">
            <b className="text-fg">{event.atIst}</b> · {event.countdown}
            {event.instrument === '' ? null : <> · touches {event.instrument}</>}
          </p>
        </div>
        <ScreenTour tourKey="agent-event" steps={TOUR} />
      </section>
      {demo ? <DemoBadge className="mb-4" /> : null}
      <SlotTimeline slot={event.slot} />
      <EventCardView event={event} />
    </>
  );
}

/**
 * Where this card sits in the event: the day before, two hours before, the
 * release, then the checks between events. The slot is the server’s; a re-check
 * outside the two slots marks none of them.
 */
function SlotTimeline({ slot }: { slot: EventCardResponse['slot'] }) {
  const at = slot === 'event_24h' ? 0 : slot === 'event_2h' ? 1 : -1;
  const steps = ['Day before', '2 hours before', 'The release', 'Checks between events'];
  return (
    <ol aria-label="Where this event is" className="mb-5 grid grid-cols-2 gap-1.5 sm:grid-cols-4">
      {steps.map((step, i) => (
        <li
          key={step}
          aria-current={i === at ? 'step' : undefined}
          className={`rounded-section border px-3 py-2 text-[13px] font-semibold ${
            i === at
              ? 'border-kisa bg-kisa-soft text-kisa-deep'
              : i < at
                ? 'border-line bg-paper-2 text-fg-3'
                : 'border-line bg-raised text-fg-2'
          }`}
        >
          {i < at ? '✓ ' : null}
          {step}
          {i === at ? <span className="block text-xs font-medium">This card</span> : null}
        </li>
      ))}
    </ol>
  );
}

function NoCardYet() {
  return (
    <>
      <nav aria-label="Breadcrumb" className="mb-2 text-sm font-semibold">
        <Link href="/agent" className="text-fg-2 hover:text-fg">
          ← Event agent
        </Link>
      </nav>
      <h1 className="mt-3.5 text-[28px] font-bold">No card for this yet</h1>
      <p className="text-fg-2 mt-2 max-w-prose text-[15px]">
        The agent writes a card the day before an event it watches, and again two hours before.
        Until then there is nothing to read here. Nothing is placed without your slide.
      </p>
    </>
  );
}
