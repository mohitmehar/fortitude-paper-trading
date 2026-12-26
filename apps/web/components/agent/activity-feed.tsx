import Link from 'next/link';

import { FeedRows } from './feed-rows';
import type { ActivityResponse } from '../../lib/wire/agent';

/**
 * The agent's whole activity feed (S23, A5), on its own page.
 *
 * Every proposal, every rejection **with the rule that blocked it**, every
 * placed action and every event card, with the no-op checks collapsed into one
 * line. A row links to "Why did this happen" where there is an order behind it,
 * so the whole chain — facts, card, approval, order — is one tap away.
 *
 * The filter is the server's (`?filter=`), so a long feed is filtered where it
 * is stored rather than in the browser. Nothing here approves anything.
 */
export function ActivityFeed({
  feed,
  filter,
}: {
  feed: ActivityResponse;
  filter: 'all' | 'proposals' | 'blocks' | 'orders';
}) {
  return (
    <>
      <nav aria-label="Filter" className="mb-2 flex flex-wrap gap-1.5">
        {feed.filters.map((option) => (
          <Link
            key={option.id}
            href={option.id === 'all' ? '/agent/activity' : `/agent/activity?filter=${option.id}`}
            aria-current={filter === option.id ? 'true' : undefined}
            className={`inline-flex min-h-11 items-center rounded-full border px-[13px] text-[13px] font-medium ${
              filter === option.id
                ? 'border-fg bg-fg text-white'
                : 'border-line-strong bg-raised text-fg-2 hover:text-fg'
            }`}
          >
            {option.label}
          </Link>
        ))}
      </nav>
      <FeedRows rows={feed.rows} emptyNote={feed.emptyNote} />
    </>
  );
}
