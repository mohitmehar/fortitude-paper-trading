import { Suspense } from 'react';

import { AutomateTeaser } from '@/components/home/automate-teaser';
import { HomeHero } from '@/components/home/home-hero';
import { Lead, hasLead } from '@/components/home/lead';
import { Markets } from '@/components/home/markets';
import { MoneyCard, MoneyCardFrame } from '@/components/home/money-card';
import { NeedsYou } from '@/components/home/needs-you';
import { NoSummaryYet, SummaryCard } from '@/components/home/summary-card';
import { soft } from '@/lib/server/soft';
import { getDecide, getHomeAlerts, getHomeName } from '@/lib/api/home';

export const metadata = { title: 'Home · Fortitude' };

export const instant = false;

/**
 * S11, home (`docs/design/kisa/home.html`).
 *
 * The greeting and the ask bar draw at once; every card below reads the api on
 * its own inside a `<Suspense>`, so a slow or failing read empties one card
 * rather than the screen. Nothing on home is invented: each card's source is
 * named in its own file, and design elements with no data source yet (habit
 * nudges) are left out rather than faked. His first name is `/v1/me`'s
 * `first_name`; "+Rs X today" is `/v1/trades/closed`'s realised day.
 *
 * Home is reachable from a push (the "Alerts are on" test opens it), so it
 * carries no slide and approves nothing (rule 15).
 */
export default function HomePage() {
  return (
    <div className="mx-auto w-full max-w-[1180px]">
      <section className="min-[56.25rem]:mt-7 min-[56.25rem]:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)] mt-2 grid items-start gap-[22px]">
        <div className="min-w-0">
          <Suspense fallback={<HomeHero name={null} />}>
            <HeroSlot />
          </Suspense>
          <Suspense fallback={null}>
            <NeedsYouSlot />
          </Suspense>
        </div>
        {/* On a phone the money comes first, so the balance and "if every
            stop hit" are on the first screen; Kisa's questions follow. */}
        <div className="max-[56.24rem]:order-first min-w-0">
          <Suspense
            fallback={
              <MoneyCardFrame>
                <p className="text-fg-3 mt-4 text-sm">Reading your account…</p>
              </MoneyCardFrame>
            }
          >
            <MoneyCard />
          </Suspense>
        </div>
      </section>

      <Suspense fallback={null}>
        <LeadSlot />
      </Suspense>

      <section
        aria-label="Today"
        className="min-[56.25rem]:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)] mt-[30px] grid items-start gap-[22px]"
      >
        <Suspense fallback={<NoSummaryYet />}>
          <SummarySlot />
        </Suspense>
        <Suspense fallback={null}>
          <AutomateTeaser />
        </Suspense>
      </section>

      <Suspense fallback={null}>
        <Markets />
      </Suspense>
    </div>
  );
}

async function HeroSlot() {
  const name = await getHomeName().catch(soft);
  return <HomeHero name={name ?? null} />;
}

async function NeedsYouSlot() {
  const alerts = await getHomeAlerts().catch(soft);
  const row = alerts?.needsYou;
  if (!row) return null;
  return <NeedsYou title={row.title} body={row.body} href={row.href} />;
}

async function LeadSlot() {
  const decide = await getDecide().catch(soft);
  return hasLead(decide) ? <Lead decide={decide} /> : null;
}

async function SummarySlot() {
  const alerts = await getHomeAlerts().catch(soft);
  return alerts?.summaryDay ? <SummaryCard day={alerts.summaryDay} /> : <NoSummaryYet />;
}
