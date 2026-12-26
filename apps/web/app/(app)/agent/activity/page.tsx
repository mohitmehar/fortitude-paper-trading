import Link from 'next/link';

import { ActivityFeed } from '@/components/agent/activity-feed';
import { ApiState } from '@/components/api-state';
import { DemoBadge } from '@/components/demo-notice';
import { ScreenTitle } from '@/components/screen-title';
import { getAgentActivity } from '@/lib/api/server';
import { activity } from '@/lib/fixtures/agent';
import { fixturesOn } from '@/lib/server/origin';
import { unstable_rethrow } from 'next/navigation';

export const metadata = { title: 'Agent activity · Fortitude' };

export const instant = false;

const FILTERS = ['all', 'proposals', 'blocks', 'orders'] as const;
type Filter = (typeof FILTERS)[number];

const BLURB =
  'Every suggestion, every one that was blocked and why, and every trade you confirmed.';

/**
 * S23's feed (A5): everything the agent proposed, was blocked from, or did.
 * Read from `GET /v1/agent/activity`; the invented feed is only drawn under
 * `FORTITUDE_FIXTURES=1`, with a badge.
 */
export default async function AgentActivityPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const query = await searchParams;
  const asked = typeof query.filter === 'string' ? query.filter : 'all';
  const filter: Filter = (FILTERS as readonly string[]).includes(asked) ? (asked as Filter) : 'all';

  if (fixturesOn()) {
    return (
      <>
        <Crumb />
        <ScreenTitle title="What the agent has done">{BLURB}</ScreenTitle>
        <DemoBadge className="mb-4" />
        <div className="panel px-5 py-4">
          <ActivityFeed feed={activity(filter === 'all' ? null : filter)} filter={filter} />
        </div>
      </>
    );
  }
  let read:
    | { ok: true; feed: Awaited<ReturnType<typeof getAgentActivity>> }
    | { ok: false; error: unknown };
  try {
    read = { ok: true, feed: await getAgentActivity(filter) };
  } catch (error) {
    unstable_rethrow(error);
    read = { ok: false, error };
  }
  return (
    <>
      <Crumb />
      <ScreenTitle title="What the agent has done">{BLURB}</ScreenTitle>
      {read.ok ? (
        <div className="panel px-5 py-4">
          <ActivityFeed feed={read.feed} filter={filter} />
        </div>
      ) : (
        <ApiState error={read.error} />
      )}
    </>
  );
}

function Crumb() {
  return (
    <nav aria-label="Breadcrumb" className="text-fg-3 mb-2 text-[13px]">
      <Link href="/agent" className="hover:text-fg">
        ← Event agent
      </Link>
    </nav>
  );
}
