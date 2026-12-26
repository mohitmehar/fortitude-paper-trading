import Link from 'next/link';

import { MoneyText } from '@fortitude/ui';

import type { ActivityKind, ActivityRow } from '../../lib/wire/agent';

/**
 * The agent's feed rows, drawn as the design's `.feed`: a coloured dot, the
 * server's sentence, its time, and "Why?" where there is something behind it.
 *
 * Every sentence is code's (the api's `activity` writes them); a rejection
 * names the rule that blocked it. Nothing here approves anything.
 */

const DOTS: Record<ActivityKind, string> = {
  proposed: 'bg-go',
  event_card: 'bg-go',
  rejected: 'bg-risk',
  placed: 'bg-gain',
  noop: 'bg-fg-3',
};

/** The design's four chips, mapped to the api's row kinds. */
export const FEED_FILTERS = {
  all: null,
  proposals: ['proposed', 'event_card'],
  blocks: ['rejected'],
  orders: ['placed'],
} as const satisfies Record<string, readonly ActivityKind[] | null>;

export type FeedFilter = keyof typeof FEED_FILTERS;

export function keepRow(filter: FeedFilter, row: ActivityRow): boolean {
  const kinds: readonly ActivityKind[] | null = FEED_FILTERS[filter];
  return kinds === null || kinds.includes(row.kind);
}

export function FeedRows({ rows, emptyNote }: { rows: readonly ActivityRow[]; emptyNote: string }) {
  if (rows.length === 0) return <p className="text-fg-2 py-3 text-sm">{emptyNote}</p>;
  return (
    <ul className="m-0 list-none p-0">
      {rows.map((row) => (
        <li
          key={row.id}
          data-kind={row.kind}
          className={`border-line grid grid-cols-[14px_minmax(0,1fr)_auto] gap-3 border-b px-0.5 py-3 text-sm last:border-b-0 ${
            row.kind === 'noop' ? 'text-fg-3' : ''
          }`}
        >
          <span aria-hidden="true" className={`mt-1.5 size-2.5 rounded-full ${DOTS[row.kind]}`} />
          <div className="min-w-0">
            <p className={row.kind === 'noop' ? '' : 'text-fg font-semibold'}>
              {row.count === undefined ? null : (
                <>
                  <span className="num">{row.count}</span>{' '}
                </>
              )}
              {row.text}
              {row.paise === undefined ? null : (
                <>
                  {' '}
                  <MoneyText
                    paise={row.paise}
                    whole
                    signed
                    tone={row.paise.startsWith('-') ? 'down' : 'up'}
                  />
                </>
              )}
            </p>
            <p className="text-fg-3 num mt-0.5 text-xs">{row.at}</p>
          </div>
          {row.href === undefined ? (
            <span />
          ) : (
            <Link
              href={row.href}
              aria-label={row.kind === 'event_card' ? 'Open the event card' : 'Why did this happen'}
              className="text-link hover:text-link-hover mt-0.5 self-start whitespace-nowrap text-[13px] font-semibold"
            >
              {row.kind === 'event_card' ? 'Open card' : 'Why?'}
            </Link>
          )}
        </li>
      ))}
    </ul>
  );
}
