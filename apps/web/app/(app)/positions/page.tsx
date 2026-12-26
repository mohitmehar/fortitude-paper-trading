import { ApiState } from '@/components/api-state';
import { DemoBadge } from '@/components/demo-notice';
import { LivePositions } from '@/components/live-positions';
import { PositionsView } from '@/components/positions-view';
import { ScreenTitle } from '@/components/screen-title';
import { StopScreen } from '@/components/stop-screen';
import { HeadTag, ScreenHead } from '@/components/trust/screen-head';
import { getAccount, getClosedTrades, getOrders, getPositionsWithRisk } from '@/lib/api/server';
import { fixturesOn } from '@/lib/server/origin';
import { readInstruments, rupeePricesFor } from '@/lib/server/position-prices';
import { unstable_rethrow } from 'next/navigation';

export const metadata = { title: 'Positions · Fortitude' };

export const instant = false;

const BLURB = 'Every one has a stop. It triggers on mark price.';

/** Entries still waiting to fill, as the order list names their states. */
const WAITING = new Set(['approved', 'sent', 'partly_filled']);

/**
 * S25. Read from the server on every visit. Only under `FORTITUDE_FIXTURES=1` is
 * it the invented walk-through, and then it says so at the top.
 *
 * The design puts the brake beside the trades (docs/design/kisa/positions.html),
 * so the STOP card from S26 sits in the side column on a wide screen and under
 * the trades on a phone. It is the same component as `/stop`, reading the same
 * server state; nothing about it changes by being here. STOP approves nothing,
 * so this push-reachable screen still carries no slide (rule 15).
 */
export default async function PositionsPage() {
  if (fixturesOn()) {
    return (
      <>
        <ScreenTitle title="Positions">{BLURB}</ScreenTitle>
        <DemoBadge className="mb-4" />
        <PositionsView />
      </>
    );
  }
  const [held, orders, account, instruments, closed] = await Promise.allSettled([
    getPositionsWithRisk(),
    getOrders(),
    getAccount(),
    readInstruments(),
    getClosedTrades(30),
  ]);

  const head = (tour: boolean) => (
    <ScreenHead
      label="Positions"
      title="Your trades"
      lead={BLURB}
      tags={<HeadTag live>In rupees · live prices</HeadTag>}
      tourKey={tour ? 'positions' : undefined}
      tour={tour ? TOUR : undefined}
    />
  );

  if (held.status === 'rejected' || orders.status === 'rejected') {
    unstable_rethrow(
      held.status === 'rejected' ? held.reason : (orders as PromiseRejectedResult).reason,
    );
    return (
      <>
        {head(false)}
        <ApiState
          error={
            held.status === 'rejected' ? held.reason : (orders as PromiseRejectedResult).reason
          }
        />
        <div className="mt-6 max-w-md">
          <StopScreen compact />
        </div>
      </>
    );
  }

  const { positions, risk } = held.value;
  const waiting = orders.value.filter((o) => o.role === 'entry' && WAITING.has(o.state)).length;
  const stopsOn = positions.filter((p) => p.protected).length;

  return (
    <>
      {head(true)}
      <LivePositions
        positions={positions}
        orders={orders.value}
        risk={risk}
        rupees={rupeePricesFor(
          positions,
          instruments.status === 'fulfilled' ? instruments.value : [],
        )}
        account={account.status === 'fulfilled' ? account.value : null}
        closed={closed.status === 'fulfilled' ? closed.value.trades : null}
        aside={<StopScreen compact running={{ waiting, stopsOn }} />}
      />
    </>
  );
}

/**
 * The screen's tour. Steps point at parts that may not be drawn (no trade near
 * its stop, nothing half filled); the tour skips a step whose target is absent.
 */
const TOUR = [
  {
    el: '[data-part="near-nudge"]',
    text: 'This one needs a look: it is close to its stop. Nothing is broken, and the stop is doing its job. I just want you to see it.',
  },
  {
    el: '[data-part="partly-nudge"]',
    text: 'This order is only partly filled. The stop covers what filled; your call whether to keep waiting for the rest.',
  },
  {
    el: '[data-part="all-stops"]',
    text: 'If every stop hit at once, this is the most you would lose, all together. Every trade has a stop, so this number is never open-ended.',
  },
  {
    el: '#stop-everything-card',
    text: 'The brake. One tap pauses every rule, strategy and agent and cancels orders that have not filled. Your stops stay.',
  },
] as const;
