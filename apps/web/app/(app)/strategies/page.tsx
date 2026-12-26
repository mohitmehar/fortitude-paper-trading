import Link from 'next/link';

import { Callout } from '@fortitude/ui';

import { Badge, Label } from '@/components/agent/bits';
import { ApiState } from '@/components/api-state';
import { KisaTip } from '@/components/kisa-tip';
import { ScreenTour } from '@/components/marketplace/screen-tour';
import { SortedStrategies, StrategyTile } from '@/components/marketplace/strategy-list';
import { getMarketplace } from '@/lib/api/server';
import { unstable_rethrow } from 'next/navigation';

export const metadata = { title: 'Strategies · Fortitude' };
/**
 * A blocking route: the whole screen is this read, so there is no useful shell
 * to prerender ahead of it. `cacheComponents` offers streaming, caching or
 * blocking; caching a figure a trader acts on is the one option that is never
 * right here.
 */
export const instant = false;

const TOUR = [
  {
    el: '#strategy-sort-bots',
    text: (
      <>
        Sorted by how sturdy each strategy is, then by its deepest fall. <b>Never by return</b>, and
        nothing here is ranked “best”.
      </>
    ),
  },
  {
    el: '#switchable dl',
    text: 'Worst month and deepest fall come first, in rupees. Ask yourself: could I sit through that? Only then look at what it made.',
  },
  {
    el: '#desk',
    text: 'These are not ready. Some are in their 14 days on paper; some did not pass, and we show them so you can see the checks are real.',
  },
  {
    el: '#gate',
    text: 'The checks every strategy passes before you can switch it on. After that, we recheck it every week.',
  },
];

/**
 * S17, the strategy marketplace (M1), on the design's card grid.
 *
 * The list arrives in the server's order — robustness, then the smaller deepest
 * fall, then name — and "How sturdy it is" draws it in that order. The other
 * order is the smallest deepest fall. **Return is never a sort key**, and there
 * are no ranks, no "best" and no "recommended".
 *
 * Listed and Watch strategies are in the first section; a row the server marks
 * as not switchable for him (`blocked_reason`) carries the server's sentence on
 * its card. Paper and Candidate ones are "Still on our desk". Every row is only
 * there because `GET /v1/strategies` sent it.
 *
 * Left out, because the list does not send it: each card's sparkline and the
 * reference account line ("On a ₹25,000 account…"), which the strategy's own
 * page shows from its card.
 */
export default async function StrategiesPage() {
  // A failed read keeps the page's frame (the title, the note and how a
  // strategy gets here) and says what failed where the cards would be.
  let failed: unknown = null;
  let data: Awaited<ReturnType<typeof getMarketplace>> = { strategies: [] };
  try {
    data = await getMarketplace();
  } catch (error) {
    unstable_rethrow(error);
    failed = error;
  }
  const { strategies, note } = data;
  const open = strategies.filter((s) => s.status === 'Listed' || s.status === 'Watch');
  const desk = strategies.filter((s) => s.status !== 'Listed' && s.status !== 'Watch');
  // Two lists, by who the idea comes from. A strategy the api has not sectioned
  // (an older api) goes in a third, so nothing disappears.
  const groups = [
    { id: 'bots', title: BOTS, note: 'Ideas the bot platforms run, rebuilt and tested by us' },
    { id: 'desk', title: DESK, note: 'Methods from published trading-desk research' },
    { id: 'more', title: 'More strategies', note: 'Not sorted into a list yet' },
  ].map((g) => ({
    ...g,
    open: open.filter((s) => (s.section ?? 'more') === g.id),
    waiting: desk.filter((s) => (s.section ?? 'more') === g.id),
  }));

  return (
    <>
      <nav aria-label="Breadcrumb" className="text-fg-3 mt-1 text-[13px]">
        <Link href="/automate" className="text-fg-2 hover:text-fg">
          Automate
        </Link>{' '}
        › Strategies
      </nav>
      <div className="mb-[18px] mt-2 flex flex-wrap items-end justify-between gap-[18px]">
        <div>
          <h1 className="text-[30px] font-bold leading-[1.08] sm:text-[40px]">Tested strategies</h1>
          <p className="text-fg-2 mt-2 max-w-[560px] text-[15px]">
            Made by Fortitude for gold, silver, oil and US stocks, and tested with this market’s
            real fees and funding. You run them on paper, with live prices, and choose whether each
            one asks you first or places its trades for you.
          </p>
        </div>
        <ScreenTour tourKey="strategies" steps={TOUR} />
      </div>

      {note === undefined || (open.length === 0 && failed === null) ? null : (
        <Callout tone="info" className="mt-4">
          {note}
        </Callout>
      )}

      {failed !== null ? (
        <div className="mt-[34px]">
          <ApiState error={failed} />
        </div>
      ) : strategies.length === 0 || open.length === 0 ? (
        <div className="rounded-card border-line bg-raised mt-[34px] border p-5 text-sm">
          <p className="font-semibold">No strategy is listed yet.</p>
          <p className="text-fg-2 mt-1.5">
            A strategy only appears here once it has passed every check in{' '}
            <a href="#gate" className="text-link hover:text-link-hover">
              How a strategy gets here
            </a>
            , including its days on paper. Nothing can be switched on before that, and we would
            rather show you none than one that has not earned it.
          </p>
          <p className="text-fg-2 mt-1.5">
            {desk.length > 0
              ? 'The ones still being tested are listed below. You can read them, but not switch them on.'
              : 'Ideas still being tested are not shown yet. Meanwhile you can write a rule of your own, which gets the same tests.'}
          </p>
        </div>
      ) : null}

      {failed !== null
        ? null
        : groups.map((g) =>
            // A list with nothing to switch on is hidden while another list has
            // some, so the screen opens on what he can run. When none can be
            // switched on, every list stays, to show what is being tested.
            (g.open.length === 0 && g.waiting.length === 0 && g.id === 'more') ||
            (g.open.length === 0 && open.length > 0) ? null : (
              <section
                key={g.id}
                id={`section-${g.id}`}
                aria-labelledby={`section-${g.id}-h`}
                className="mt-[34px]"
              >
                <div className="mb-3 flex flex-wrap items-baseline justify-between gap-3">
                  <h2 id={`section-${g.id}-h`} className="text-xl font-bold">
                    {g.title}
                  </h2>
                  <span className="text-fg-3 text-[13px]">{g.note} · After fees and funding</span>
                </div>
                {g.open.length === 0 ? (
                  <p className="text-fg-2 text-sm">Nothing here can be switched on yet.</p>
                ) : (
                  <div id={g.id === 'bots' ? 'switchable' : undefined}>
                    <SortedStrategies rows={g.open} id={`strategy-sort-${g.id}`} />
                  </div>
                )}
                {g.waiting.length === 0 ? null : (
                  <div id={g.id === 'bots' ? 'desk' : undefined} className="mt-5">
                    <p className="text-fg-3 mb-3 text-[13px]">
                      Still being tested. You can read them, but not switch them on yet.
                    </p>
                    <ul
                      aria-label={`${g.title}, being tested`}
                      className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3"
                    >
                      {g.waiting.map((s) => (
                        <li key={s.slug}>
                          <StrategyTile strategy={s} desk />
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </section>
            ),
          )}

      <div className="mt-[34px]">
        <KisaTip
          id="strategies-worst-first"
          title={
            <>
              <b>Why the worst numbers come first.</b> Every card shows its worst month and deepest
              fall before what it made. That’s on purpose.
            </>
          }
          reasons={[
            'A strategy you quit in its worst month never gets to its good ones',
            'If you can’t sit through that fall in rupees, the return doesn’t matter',
            'Return is never a sort here, because high returns often come with deep falls',
          ]}
          ack="Makes sense"
        />
      </div>

      <section
        id="gate"
        aria-labelledby="gate-h"
        className="rounded-card border-line bg-raised mt-[34px] border p-5 sm:p-[22px]"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 id="gate-h" className="text-xl font-bold">
            How a strategy gets here
          </h2>
          <Badge>The same checks for every strategy</Badge>
        </div>
        <p className="text-fg-2 mt-1.5 text-[13px]">
          We test every idea against all of these before it gets a Switch on button. Most ideas stop
          somewhere along the way.
        </p>
        <ol className="mt-3.5 grid gap-y-2 sm:grid-cols-3 lg:grid-cols-6">
          {GATE.map(([title, line], index) => (
            <li
              key={title}
              className="relative grid grid-cols-[34px_minmax(0,1fr)] gap-x-1 py-1.5 text-[13.5px] leading-snug sm:block sm:pb-1 sm:pr-3 sm:pt-3"
            >
              {index === GATE.length - 1 ? null : (
                <span
                  aria-hidden="true"
                  className="bg-kisa-soft absolute left-[26px] right-0 top-[25px] hidden h-0.5 lg:block"
                />
              )}
              <span
                className={`num relative z-[1] row-span-2 mb-2 flex size-[26px] items-center justify-center rounded-full text-xs font-bold ${
                  index === GATE.length - 1 ? 'bg-kisa text-white' : 'bg-kisa-soft text-kisa-deep'
                }`}
              >
                {index + 1}
              </span>
              <b className="mb-0.5 block text-sm">{title}</b>
              <span className="text-fg-2">{line}</span>
            </li>
          ))}
        </ol>
        <div className="border-line mt-4 border-t pt-4">
          <Label>What each label means</Label>
          <ul className="text-fg-2 mt-3 flex flex-wrap gap-x-[18px] gap-y-2 text-[13px]">
            <li>
              <b className="text-fg">Candidate</b> · being tested
            </li>
            <li>
              <b className="text-fg">Paper</b> · in its 14 days on paper
            </li>
            <li>
              <b className="text-fg">Listed</b> · passed, you can switch it on
            </li>
            <li>
              <b className="text-fg">Watch</b> · drifted from its test; no new switch-ons
            </li>
            <li>
              <b className="text-fg">Retired</b> · no new switch-ons; running copies stop new
              entries; their stops stay
            </li>
          </ul>
        </div>
      </section>

      <section className="rounded-card border-line bg-raised mt-[30px] flex flex-wrap items-center justify-between gap-4 border p-5 sm:p-[22px]">
        <div>
          <h2 className="text-lg font-bold">Rather write your own?</h2>
          <p className="text-fg-2 text-sm">
            Tell Kisa your idea in plain words. It gets the same tests before it runs.
          </p>
        </div>
        <Link
          href="/rules"
          className="rounded-control border-line-strong hover:bg-hover inline-flex min-h-11 items-center border px-[18px] text-sm font-semibold"
        >
          Write a rule
        </Link>
      </section>

      <p className="text-fg-3 mt-5 max-w-prose text-[13px]">
        Past results with costs included. They are not a forecast.
      </p>
    </>
  );
}

const BOTS = 'Backtested and standard algo bots';
const DESK = 'Trading-desk style';

/** The robustness gate as `fortitude_worker.lab.gate` runs it, then D5's paper run. */
const GATE: readonly (readonly [string, string])[] = [
  ['Makes money after costs', 'Real fees, funding and slippage taken out.'],
  ['Survives double costs', 'Still positive if every cost were twice as high.'],
  ['At least 30 trades', 'Fewer than that is luck, not a record.'],
  ['Holds up stretch by stretch', 'The test is cut into blocks, and most blocks must make money.'],
  [
    'Survives reshuffles',
    'The trades are reshuffled and resampled; few of those may end in a loss.',
  ],
  ['14 days on paper', 'Run live on paper; the signals must match the backtest.'],
];
