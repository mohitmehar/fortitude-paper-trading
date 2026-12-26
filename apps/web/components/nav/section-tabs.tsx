'use client';

import Link from 'next/link';
import { usePathname, useSearchParams } from 'next/navigation';

import { cn } from '@fortitude/ui';

/**
 * The sections inside one place, as one row of pills that stays under the
 * header while the page scrolls, so a trader moves between them with one tap
 * instead of going back to the place's front page. On a phone the row runs
 * edge to edge and scrolls sideways if it ever runs out of room.
 *
 * Moving between sections swaps the page (`replace`), like the tab bar:
 * Back leaves the place rather than replaying each section.
 */

const SYMBOL = /^[A-Za-z0-9_-]{1,40}$/;

export interface Section {
  href: string;
  label: string;
  /** Paths that count as this section; defaults to `href` and below it. */
  match?: readonly string[];
}

export function sectionActive(pathname: string, s: Section): boolean {
  const match = s.match ?? [s.href];
  return match.some((m) => pathname === m || pathname.startsWith(`${m}/`));
}

export function SectionTabs({
  label,
  sections,
  className,
}: {
  label: string;
  sections: readonly Section[];
  className?: string;
}) {
  const pathname = usePathname();
  return (
    <nav
      aria-label={label}
      className={cn(
        'bg-bg/95 sticky z-20 -mx-4 mb-4 px-4 py-2 backdrop-blur-[14px]',
        'min-[47.5625rem]:static min-[47.5625rem]:mx-0 min-[47.5625rem]:bg-transparent min-[47.5625rem]:px-0 min-[47.5625rem]:py-0 min-[47.5625rem]:backdrop-blur-none',
        'top-[var(--shell-top,64px)]',
        className,
      )}
    >
      <ul className="bg-paper-2 flex w-max max-w-full gap-1 overflow-x-auto rounded-full p-1 [scrollbar-width:none]">
        {sections.map((s) => {
          const on = sectionActive(pathname, s);
          return (
            <li key={s.href} className="shrink-0">
              <Link
                href={s.href}
                replace
                aria-current={on ? 'page' : undefined}
                className={cn(
                  'inline-flex min-h-11 items-center whitespace-nowrap rounded-full px-4 text-sm font-semibold',
                  on ? 'bg-raised text-fg shadow-soft' : 'text-fg-2 hover:text-fg',
                )}
              >
                {s.label}
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}

/**
 * Trade's three ways in - the ticket, the chart and chat - for the same market: on a
 * chart the ticket tab carries its market, and on a ticket the chart tab opens
 * that market's chart (gold when none is picked). Left off the review card, so
 * nothing sits between a trader and the slide.
 */
export function TradeSections() {
  const pathname = usePathname();
  // The ticket's market lives in its query (the layout wraps this in Suspense).
  const m = useSearchParams().get('instrument');
  const ticketMarket = m && SYMBOL.test(m) ? m : null;
  if (
    !pathname.startsWith('/trade/ticket') &&
    !pathname.startsWith('/trade/chart') &&
    !pathname.startsWith('/trade/chat')
  ) {
    return null;
  }
  const onChart = pathname.match(/^\/trade\/chart\/([A-Za-z0-9_-]{1,40})/);
  const chart = `/trade/chart/${onChart?.[1] ?? ticketMarket ?? 'gold'}`;
  return (
    <SectionTabs
      label="Ways to trade"
      sections={[
        {
          href: onChart ? `/trade/ticket?instrument=${onChart[1]}` : '/trade/ticket',
          label: 'Simple',
          match: ['/trade/ticket'],
        },
        { href: chart, label: 'Chart', match: ['/trade/chart'] },
        { href: '/trade/chat', label: 'Chat', match: ['/trade/chat'] },
      ]}
    />
  );
}

export const POSITIONS_SECTIONS: readonly Section[] = [
  { href: '/positions', label: 'Open trades' },
  { href: '/orders', label: 'History' },
];

export const AUTOMATE_SECTIONS: readonly Section[] = [
  { href: '/automate', label: 'Overview' },
  { href: '/rules', label: 'Your rules' },
  { href: '/strategies', label: 'Strategies' },
  { href: '/agent', label: 'Event agent' },
];
