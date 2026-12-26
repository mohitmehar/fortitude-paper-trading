import Link from 'next/link';
import { notFound } from 'next/navigation';

import { ApiState } from '@/components/api-state';
import { ScreenTour } from '@/components/marketplace/screen-tour';
import { StrategyCardView } from '@/components/marketplace/strategy-card-view';
import { ScreenTitle } from '@/components/screen-title';
import { getStrategyCard, getSwitchOnDefaults } from '@/lib/api/server';
import { ApiError } from '@/lib/api/transport';
import type { SwitchOnDefaults } from '@/lib/wire/marketplace';
import { unstable_rethrow } from 'next/navigation';

export const metadata = { title: 'Strategy · Fortitude' };

/** The slug is in the path, so the shell's current-nav read happens at request time. */
export const instant = false;

const TOUR = [
  {
    el: '#strategy-figures',
    text: 'The worst month and the deepest fall come first, in rupees. If you could not sit through those, the return does not matter.',
  },
  {
    el: '#strategy-rules',
    text: 'Every rule it follows, in plain words, with where the idea came from.',
  },
  {
    el: '#strategy-switch-on',
    text: 'Switch it on here, inside limits you set. You choose whether it asks you before each trade or places them for you.',
  },
];

/**
 * S18, from `GET /v1/strategies/{slug}`, with switch-on (S19) folded in as a
 * sheet over the page.
 *
 * A slug the desk has not published (Candidate, Retired) is a plain not-found,
 * the same as a slug that was never real, and that is the api's answer rather
 * than a check here: `strategies.card` raises 404 for a row with no stored
 * figures, because an invented number on a strategy card is worse than no card.
 *
 * The switch-on defaults are read only when the card says he can switch it on.
 * If that read fails, the button falls back to the switch-on page, which shows
 * the failure in full, rather than this page failing for a side panel.
 */
export default async function StrategyPage({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params;
  let card: Awaited<ReturnType<typeof getStrategyCard>>;
  try {
    card = await getStrategyCard(slug);
  } catch (error) {
    unstable_rethrow(error);
    if (error instanceof ApiError && error.status === 404) notFound();
    return (
      <>
        <ScreenTitle title="Strategy" />
        <ApiState error={error} />
      </>
    );
  }

  let defaults: SwitchOnDefaults | undefined;
  if (card.canSwitchOn) {
    try {
      defaults = await getSwitchOnDefaults(slug);
    } catch (error) {
      unstable_rethrow(error);
      defaults = undefined;
    }
  }

  return (
    <>
      <nav aria-label="Breadcrumb" className="text-fg-3 mb-3 mt-1 text-[13px]">
        <Link href="/automate" className="text-fg-2 hover:text-fg">
          Automate
        </Link>{' '}
        ›{' '}
        <Link href="/strategies" className="text-fg-2 hover:text-fg">
          Strategies
        </Link>{' '}
        › {card.name}
      </nav>
      <StrategyCardView
        card={card}
        switchOn={defaults}
        tour={<ScreenTour tourKey="strategy" steps={TOUR} className="shrink-0" />}
      />
    </>
  );
}
