import Link from 'next/link';
import type { ReactNode } from 'react';

import { cn } from '@fortitude/ui';

import { KisaFace } from '@/components/kisa';
import { WorstBeforeBest } from '@/components/marketplace/worst-before-best';
import { BADGE_PLAIN, BADGE_WARN, BTN_GO, BTN_SOFT, CARD } from '@/components/onboarding/styles';
import { soft } from '@/lib/server/soft';
import { getMarketplace, getNews } from '@/lib/api/server';

/**
 * The section home leads with, picked by his answer to "How do you decide?"
 * (G5, `/v1/me/settings`). What each answer promises is written once, in
 * `components/onboarding/decide-info.tsx`; this draws it, from real data:
 *
 * - news: the newest headlines (`/v1/news`), each with "Trade this";
 * - research: the research view per instrument (`/news/<symbol>`);
 * - charts, and a link or screenshot (coming later): the gold chart;
 * - a strategy: the marketplace's first three (`/v1/strategies`), worst first.
 *
 * Anything that cannot be read is left out; the lead then shrinks to its door.
 */

const WHY: Readonly<Record<string, { h: string; why: string }>> = {
  news: {
    h: 'What’s in the news for your markets',
    why: 'You told me you decide from news, so headlines come first.',
  },
  research: {
    h: 'What the research says',
    why: 'You told me you decide from analyst research, so research comes first.',
  },
  charts: {
    h: 'Gold’s chart is up first',
    why: 'You told me you decide from charts, so the gold chart comes first.',
  },
  link: {
    h: 'Gold’s chart is up first, for now',
    why: 'You told me you start from a link or screenshot. That’s coming later, so the gold chart comes first for now.',
  },
  strategy: {
    h: 'Plans you can watch on paper',
    why: 'You told me you’d let a strategy do it, so strategies come first.',
  },
};

export function hasLead(decide: string | null): decide is string {
  return decide !== null && decide in WHY;
}

export async function Lead({ decide }: { decide: string }) {
  const lead = WHY[decide];
  if (!lead) return null;
  return (
    <section id="lead" aria-label="Picked for how you decide" className="mt-9">
      <div className="mb-3.5 flex items-center gap-2.5">
        <KisaFace size={28} className="shrink-0" />
        <p className="text-fg-2 text-sm">
          {lead.why}{' '}
          <Link href="/settings" className="text-link hover:text-link-hover font-semibold">
            Change in Settings.
          </Link>
        </p>
      </div>
      <h2 className="font-display mb-3.5 text-[22px] font-bold tracking-[-0.01em]">{lead.h}</h2>
      {decide === 'news' ? <NewsLead /> : null}
      {decide === 'research' ? <ResearchLead /> : null}
      {decide === 'charts' ? <ChartLead /> : null}
      {decide === 'link' ? (
        <div className="grid gap-3.5 md:grid-cols-2">
          <div className={cn(CARD, 'flex flex-col gap-3')}>
            <div className="flex items-center justify-between gap-3">
              <b>Paste a link or screenshot</b>
              <span className={BADGE_WARN}>Coming later</span>
            </div>
            <p className="text-fg-2 text-sm">
              Soon you’ll paste an idea someone shared, and I’ll turn it into a trade card for you
              to check. I won’t say whether the idea is good. Until then, start from the chart.
            </p>
          </div>
          <ChartLead />
        </div>
      ) : null}
      {decide === 'strategy' ? <StrategyLead /> : null}
    </section>
  );
}

function Grid({ children }: { children: ReactNode }) {
  return <div className="grid gap-3.5 md:grid-cols-3">{children}</div>;
}

async function NewsLead() {
  const news = await getNews().catch(soft);
  if (news === null || news.rows.length === 0) {
    return (
      <p className="text-fg-2 text-sm">
        {news === null
          ? 'Headlines couldn’t be read just now.'
          : 'No new headlines in the last 48 hours.'}{' '}
        <Link href="/news" className="text-link font-semibold">
          Open News
        </Link>
      </p>
    );
  }
  return (
    <>
      <Grid>
        {news.rows.slice(0, 3).map((row) => (
          <article key={row.ref} className={cn(CARD, 'flex flex-col gap-2.5')}>
            <div className="text-fg-3 flex flex-wrap items-center gap-1.5 text-xs">
              <span>{row.published.stamp}</span>
              <span>·</span>
              <span className={BADGE_PLAIN}>{news.names[row.instrument] ?? row.instrument}</span>
            </div>
            <h3 className="font-display text-[17px] font-bold leading-snug">{row.title}</h3>
            <p className="text-fg-3 text-xs">{row.domain}</p>
            <div className="mt-auto flex flex-wrap items-center gap-3">
              <Link href={row.tradeRoute} className={cn(BTN_GO, 'min-h-11 px-4 text-sm')}>
                Trade this
              </Link>
              <Link
                href={`/news/${row.instrument}`}
                className="text-link hover:text-link-hover inline-flex min-h-11 items-center text-sm font-semibold"
              >
                What happened
              </Link>
            </div>
          </article>
        ))}
      </Grid>
      <Link
        href="/news"
        className="text-link hover:text-link-hover mt-2 inline-flex min-h-11 items-center text-sm font-semibold"
      >
        All headlines
      </Link>
    </>
  );
}

async function ResearchLead() {
  const news = await getNews().catch(soft);
  const names = news ? Object.entries(news.names) : [];
  if (names.length === 0) {
    return (
      <p className="text-fg-2 text-sm">
        The research views couldn’t be read just now.{' '}
        <Link href="/news" className="text-link font-semibold">
          Open News
        </Link>
      </p>
    );
  }
  return (
    <>
      <Grid>
        {names.slice(0, 3).map(([symbol, name]) => (
          <Link
            key={symbol}
            href={`/news/${symbol}`}
            className={cn(CARD, 'hover:shadow-lift flex flex-col gap-2 transition')}
          >
            <span className={cn(BADGE_PLAIN, 'self-start')}>{name}</span>
            <b className="font-display text-[17px]">{name}: the research view</b>
            <span className="text-fg-2 text-sm">
              What the notes and numbers say, each with its date. I summarise; I don’t add a view.
            </span>
          </Link>
        ))}
      </Grid>
      {names.length > 3 ? (
        <Link
          href="/news"
          className="text-link hover:text-link-hover mt-2 inline-flex min-h-11 items-center text-sm font-semibold"
        >
          Research on all {names.length}
        </Link>
      ) : null}
    </>
  );
}

function ChartLead() {
  return (
    <div className={cn(CARD, 'flex flex-col gap-3')}>
      <div className="flex items-center gap-2.5">
        <span
          aria-hidden="true"
          className="bg-warn-bg text-amber grid size-9 place-items-center rounded-[11px] text-xs font-bold"
        >
          Au
        </span>
        <b>Gold</b>
        <span className={BADGE_PLAIN}>Paper</span>
      </div>
      <p className="text-fg-2 text-sm">
        The live chart, with Buy and Sell on it. It opens with a draft trade; only your slide places
        it.
      </p>
      <div className="flex flex-wrap gap-2.5">
        <Link href="/trade/chart/gold" className={BTN_GO}>
          Open the gold chart
        </Link>
        <Link href="/trade/ticket" className={BTN_SOFT}>
          Simple ticket instead
        </Link>
      </div>
    </div>
  );
}

async function StrategyLead() {
  const market = await getMarketplace().catch(soft);
  const rows = market?.strategies.slice(0, 3) ?? [];
  if (rows.length === 0) {
    return (
      <p className="text-fg-2 text-sm">
        {market === null
          ? 'Strategies couldn’t be read just now.'
          : 'No strategies are listed yet.'}{' '}
        <Link href="/strategies" className="text-link font-semibold">
          Open Strategies
        </Link>
      </p>
    );
  }
  return (
    <div className={CARD}>
      <ul className="flex flex-col">
        {rows.map((s) => (
          <li
            key={s.slug}
            className="border-line flex flex-wrap items-center justify-between gap-3 border-b py-3 first:pt-0 last:border-b-0"
          >
            <div className="min-w-0">
              <b>{s.name}</b>
              <div className="text-fg-3 text-xs">
                {s.instrument} · {s.statusLabel}
              </div>
              <div className="mt-1.5">
                <WorstBeforeBest
                  worstMonthPaise={s.worstMonthPaise}
                  deepestFallPaise={s.deepestFallPaise}
                  returnPaise={s.returnPaise}
                />
              </div>
              <div className="text-fg-3 mt-1 text-xs">{s.trades} trades tested</div>
            </div>
            <Link href={`/strategies/${s.slug}`} className={BTN_SOFT}>
              Look closer
            </Link>
          </li>
        ))}
      </ul>
      <p className="text-fg-3 mt-2 text-xs">
        Tested on past prices. Past results don’t promise future ones.
      </p>
    </div>
  );
}
