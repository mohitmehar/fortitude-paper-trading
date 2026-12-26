import { ScreenTitle } from '@/components/screen-title';
import { TradeCardFlow } from '@/components/trade-card-flow';
import { Callout } from '@fortitude/ui';

import { ApiState } from '@/components/api-state';
import { ShowMeAround } from '@/components/kisa';
import { DemoBadge } from '@/components/demo-notice';
import { DemoTradeCard } from '@/components/demo-trade-card';
import { getAccountFigures, type AccountFigures } from '@/lib/api/server';
import { tradeCard, tradeCardFromRule } from '@/lib/fixtures';
import { parseDraft } from '@/lib/draft';
import { readVariant } from '@/lib/leverage-variant';
import { fixturesOn } from '@/lib/server/origin';
import { unstable_rethrow } from 'next/navigation';

export const metadata = { title: 'Trade card · Fortitude' };

/**
 * The draft is in the query, so there is nothing to prerender ahead of it: the
 * route blocks rather than streaming a shell of a card that has no figures yet.
 */
export const instant = false;

/**
 * S13. With a draft in the query — which is how the chart and the ticket
 * arrive — this is the real card, built by the engine, with the leverage step
 * beside it and nudges above the slide.
 *
 * Without one it is the gallery the shell shipped: the card in its three
 * states, kept because Modules 5, 7, 8 and 9 all reuse the component and a
 * static page is the quickest way to see what they inherit.
 *
 * `?variant=A|B|C` renders one of the leverage A/B options (Q5). With no
 * variant the step falls back to a plain list of levels, which is what spec 04
 * specifies while the winner is unchosen.
 */
export default async function TradeCardPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const query = await searchParams;
  const draft = parseDraft(query);
  const variant = readVariant(typeof query.variant === 'string' ? query.variant : null);

  if (draft !== null) {
    let account: AccountFigures;
    try {
      account = await getAccountFigures();
    } catch (error) {
      unstable_rethrow(error);
      return (
        <>
          <ScreenTitle title="Review this trade" />
          <ApiState error={error} />
        </>
      );
    }
    return (
      <>
        <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
          <div>
            <p className="text-fg-3 text-xs font-semibold uppercase tracking-[0.08em]">
              Your trade card
            </p>
            <h1 className="text-[28px] font-bold leading-[1.1] sm:text-[34px]">
              Review this trade
            </h1>
            <p className="text-fg-2 mt-1.5 text-[15px]">
              Everything below is worked out by the engine. Slide when you are happy.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <span className="text-fg-3 text-xs">
              In rupees · live prices · paper, not real money
            </span>
            <ShowMeAround />
          </div>
        </div>
        <TradeCardFlow
          draft={draft}
          variant={variant}
          capitalPaise={account.freePaise.toString()}
          equityPaise={account.equityPaise.toString()}
          inUsePaise={account.inUsePaise.toString()}
        />
      </>
    );
  }

  return (
    <>
      <ScreenTitle title="Trade card">Review it, then slide to place.</ScreenTitle>
      <Callout tone="info" className="mb-5 max-w-prose">
        No trade in hand. Open a chart or the ticket and the real card lands here.
      </Callout>
      {fixturesOn() ? (
        <>
          <DemoBadge className="mb-5 max-w-prose" />
          <div className="grid justify-items-center gap-8 lg:grid-cols-3 lg:justify-items-stretch">
            <section aria-label="Collapsed" className="flex flex-col gap-2">
              <h2 className="text-fg-2 text-sm">Collapsed</h2>
              <DemoTradeCard card={tradeCard} />
            </section>
            <section aria-label="Details open" className="flex flex-col gap-2">
              <h2 className="text-fg-2 text-sm">Details open</h2>
              <DemoTradeCard card={tradeCard} defaultOpen />
            </section>
            <section aria-label="AI-filled value" className="flex flex-col gap-2">
              <h2 className="text-fg-2 text-sm">From a rule: confirm the amber value</h2>
              <DemoTradeCard card={tradeCardFromRule} />
            </section>
          </div>
        </>
      ) : null}
    </>
  );
}
