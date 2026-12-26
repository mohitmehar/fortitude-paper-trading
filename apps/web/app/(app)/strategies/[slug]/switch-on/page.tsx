import Link from 'next/link';

import { notFound } from 'next/navigation';

import { Callout } from '@fortitude/ui';

import { ApiState } from '@/components/api-state';
import { SwitchOnForm } from '@/components/marketplace/switch-on-form';
import { ScreenTitle } from '@/components/screen-title';
import { switchOnPath } from '@/lib/api/browser';
import { getStrategyCard, getSwitchOnDefaults } from '@/lib/api/server';
import { ApiError } from '@/lib/api/transport';
import { unstable_rethrow } from 'next/navigation';

export const metadata = { title: 'Switch on · Fortitude' };

export const instant = false;

/**
 * S19, switch-on (M3), on a page of its own: the deep link. The strategy page
 * opens the same form as a sheet; both sign for real.
 *
 * The gate is checked here, in the endpoint, and in the risk engine: a strategy
 * that did not pass cannot be switched on through the screen, the endpoint, or
 * a direct run insert (PRD test 9). This page shows the reason instead of the
 * form, and `strategies.switch_on` refuses it again even if someone posts
 * straight to it.
 */
export default async function SwitchOnPage({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params;
  let card: Awaited<ReturnType<typeof getStrategyCard>>;
  let defaults: Awaited<ReturnType<typeof getSwitchOnDefaults>>;
  try {
    [card, defaults] = await Promise.all([getStrategyCard(slug), getSwitchOnDefaults(slug)]);
  } catch (error) {
    unstable_rethrow(error);
    if (error instanceof ApiError && error.status === 404) notFound();
    return (
      <>
        <ScreenTitle title="Switch on" />
        <ApiState error={error} />
      </>
    );
  }

  if (!card.canSwitchOn) {
    return (
      <>
        <ScreenTitle title={`Switch on ${card.name}`} />
        <div className="flex max-w-xl flex-col gap-4">
          <Callout tone="warning">
            {card.switchOnReason ?? 'This strategy cannot be switched on.'}
          </Callout>
          <Link href={`/strategies/${slug}`} className="text-link hover:text-link-hover text-sm">
            Back to the strategy
          </Link>
        </div>
      </>
    );
  }

  return (
    <>
      <ScreenTitle title={`Switch on ${card.name}`}>
        {card.statusLabel} · version {card.version}. You can stop it at any time.
      </ScreenTitle>
      <div className="panel max-w-xl p-5">
        <SwitchOnForm defaults={defaults} strategyName={card.name} signPath={switchOnPath(slug)} />
      </div>
    </>
  );
}
