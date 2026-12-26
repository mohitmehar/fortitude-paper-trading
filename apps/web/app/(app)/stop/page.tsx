import { unstable_rethrow } from 'next/navigation';
import { StopScreen, type StopRunning } from '@/components/stop-screen';
import { HeadTag, ScreenHead } from '@/components/trust/screen-head';
import { getOrders, getPositions } from '@/lib/api/server';
import { fixturesOn } from '@/lib/server/origin';

export const metadata = { title: 'Stop · Fortitude' };

/** S26. */
export const instant = false;

/** Entries still waiting to fill: what STOP cancels. */
const WAITING = new Set(['approved', 'sent', 'partly_filled']);

/**
 * S26, the brake on its own screen (the STOP card of docs/design/kisa/
 * positions.html). The halt itself is read and pressed in the browser
 * (`StopScreen`); this page only counts, from its own reads, what STOP would
 * act on, for the "Right now" chips. If those reads fail the chips are left
 * out and the button works all the same: nothing blocks STOP (rule 11).
 */
export default async function StopPage() {
  const demo = fixturesOn();
  let running: StopRunning | undefined;
  if (!demo) {
    const [positions, orders] = await Promise.allSettled([getPositions(), getOrders()]);
    for (const r of [positions, orders]) if (r.status === 'rejected') unstable_rethrow(r.reason);
    if (positions.status === 'fulfilled' && orders.status === 'fulfilled') {
      running = {
        waiting: orders.value.filter((o) => o.role === 'entry' && WAITING.has(o.state)).length,
        stopsOn: positions.value.filter((p) => p.protected).length,
      };
    }
  }
  return (
    <>
      <ScreenHead
        label="The brake"
        title="Stop"
        lead="One tap pauses everything. No questions asked."
        tags={<HeadTag>Your stops stay</HeadTag>}
        tourKey="stop"
        tour={TOUR}
      />
      <StopScreen demo={demo} running={running} />
    </>
  );
}

const TOUR = [
  {
    el: '#stop-everything-card button',
    text: 'One tap. No questions. Every rule, strategy and agent pauses, and orders that have not filled are cancelled. Your stops stay.',
  },
  {
    el: '[aria-label="Right now"]',
    text: 'This is what STOP would act on right now: what is waiting, and the stops it leaves on.',
  },
  {
    el: '#close-all',
    text: 'Closing everything is separate, and it shows you the rupee result first. Nothing closes until you say yes.',
  },
] as const;
