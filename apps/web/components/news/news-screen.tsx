'use client';

import Link from 'next/link';
import { useEffect, useMemo, useState, type ReactNode } from 'react';

import { MoneyText, Pill, cn } from '@fortitude/ui';

import { AssetMark } from '@/components/home/asset-mark';
import {
  KisaChat,
  KisaFace,
  ShowMeAround,
  useFirstVisitTour,
  type KisaTourStep,
} from '@/components/kisa';
import { readPositions } from '@/lib/api/actions';
import { fetchCandles, fetchMarketContext } from '@/lib/api/browser';
import type { PositionRow } from '@/lib/api/decode/trade';
import type { NewsResponse, ResearchResponse } from '@/lib/api/decode/news';
import type { WeekCalendar } from '@/lib/api/server';
import { countdown } from '@/lib/chart/countdown';
import type { CandlesResponse, MarketContextResponse } from '@/lib/contracts';
import { formatBps } from '@/lib/format';
import { shortInstrumentName } from '@/lib/instruments';
import {
  WEB_ID,
  byIstDay,
  istClock,
  istDayLabel,
  nyClock,
  prettyStamp,
  rowStates,
} from '@/lib/news-view';
import {
  EVENT_KIND_WORDS,
  absPct,
  behavesFrom,
  filingsFrom,
  macroFrom,
  pctOn10kPaise,
  reactionsFrom,
} from '@/lib/research';
import { useNow } from '@/lib/use-now';

import { MoveChart } from './move-chart';
import { pollWhileVisible } from '@/lib/visible';

/**
 * News and research (S16 / T5, T6, T9), on the Kisa design
 * (`docs/design/kisa/news.html`).
 *
 * One market at a time: the switcher picks it, and every card follows. All of
 * it is a read. Headlines and their "move since" come from `/v1/news`, the
 * week from the curated `/v1/calendar`, the behaviour panels from
 * `/v1/research/{symbol}`, the price and the line from the candles, and Ask
 * Kisa from `POST /v1/kisa/ask`. Nothing here says which way to trade, and no
 * figure is drawn without the source and time it came with.
 *
 * Rupee figures are on ₹10,000 of the instrument, the basis the api computes
 * "move since" on; a move in basis points is the same number of rupees on
 * ₹10,000, so no float is involved.
 */

export interface NewsScreenProps {
  symbol: string;
  news: NewsResponse;
  research: ResearchResponse | null;
  researchError: string | null;
  calendar: WeekCalendar | null;
}

const LABEL = 'text-fg-3 text-xs font-semibold uppercase tracking-[0.08em]';
const CARD = 'rounded-card border-line-strong bg-raised shadow-card border p-5';

function Card({
  id,
  title,
  aside,
  children,
  className,
}: {
  id?: string;
  title?: ReactNode;
  aside?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section
      id={id}
      className={cn(CARD, className)}
      aria-label={typeof title === 'string' ? title : undefined}
    >
      {title === undefined ? null : (
        <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
          <h2 className="text-[17px] font-bold">{title}</h2>
          {aside === undefined ? null : <span className="text-fg-3 text-xs">{aside}</span>}
        </div>
      )}
      {children}
    </section>
  );
}

function Src({ children }: { children: ReactNode }) {
  return <div className="text-fg-3 mt-1.5 text-xs">{children}</div>;
}

/** "gold" for sentences; "the Nasdaq 100" keeps its capitals. */
function word(name: string): string {
  return /^[A-Z][a-z]+$/.test(name) ? name.toLowerCase() : `the ${name}`;
}

function Signed({ bps }: { bps: number }) {
  const down = bps < 0;
  return (
    <span className={down ? 'text-down' : 'text-up'}>
      <span aria-hidden="true">{down ? '▼' : '▲'}</span>
      {formatBps(bps).replace(/^[+-]/, '')}
    </span>
  );
}

export function NewsScreen({ symbol, news, research, researchError, calendar }: NewsScreenProps) {
  const webId = WEB_ID[symbol] ?? symbol.toLowerCase();
  const name = shortInstrumentName(news.names[symbol] ?? research?.name ?? symbol);
  const markets = Object.keys(news.names);
  const nowMs = useNow();
  const now = nowMs === null ? null : new Date(nowMs);

  const [context, setContext] = useState<MarketContextResponse | null>(null);
  const [candles, setCandles] = useState<CandlesResponse | null>(null);
  const [candlesError, setCandlesError] = useState(false);
  const [held, setHeld] = useState<PositionRow | null>(null);
  // "Later" hides the note for this market until he moves to another one.
  const [laterFor, setLaterFor] = useState<string | null>(null);
  const later = laterFor === symbol;

  useEffect(() => {
    let live = true;
    readPositions()
      .then((rows) => {
        if (!live || rows === null) return;
        setHeld(rows.find((r) => r.symbol === symbol || r.symbol === webId) ?? null);
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [symbol, webId]);

  useEffect(() => {
    let live = true;
    const load = () => {
      fetchMarketContext(webId)
        .then((c) => live && setContext(c))
        .catch(() => undefined);
      fetchCandles(webId, '5m')
        .then((c) => {
          if (!live) return;
          setCandles(c);
          setCandlesError(false);
        })
        .catch(() => live && setCandlesError(true));
    };
    load();
    const stop = pollWhileVisible(load, 30_000);
    return () => {
      live = false;
      stop();
    };
  }, [webId]);

  const headlines = useMemo(() => news.rows.filter((r) => r.instrument === symbol), [news, symbol]);

  const panel = (n: string) => research?.panels.find((p) => p.name === n) ?? null;
  const behavesPanel = panel('how_it_behaves');
  const behaves = behavesPanel && !behavesPanel.hidden ? behavesFrom(behavesPanel.rawItems) : null;
  const reactionsPanel = panel('past_event_reactions');
  const reactions = reactionsPanel ? reactionsFrom(reactionsPanel.rawItems) : [];
  const filingsPanel = panel('filings_and_earnings');
  const filings = filingsPanel ? filingsFrom(filingsPanel.rawItems) : null;
  const macroPanel = panel('macro');
  const macro = macroPanel && !macroPanel.hidden ? macroFrom(macroPanel.rawItems) : [];

  const events = calendar?.events ?? [];
  const states = now === null ? null : rowStates(events, symbol, now);
  const nextEvent = states === null ? null : (events.find((e) => states.get(e.id)?.next) ?? null);
  const us = calendar?.usMarket ?? null;
  const isUs = /^(QQQB|SPYB|NVDAB|TSLAB|AAPLB)USD$/.test(symbol);

  const tour = useMemo<KisaTourStep[]>(
    () => [
      {
        el: '#news-switch',
        text: 'Pick a market. Everything on this page follows it: headlines, the week’s events and how it behaves.',
      },
      {
        el: '#news-next-event',
        text: 'The next scheduled event for this market, with a countdown. Prices often jump around these. I never say which way.',
      },
      {
        el: '#news-move',
        text: 'Tap any point on the line and I show what was in the news within an hour of it.',
      },
      {
        el: '#news-ask',
        text: 'Ask why it moved and I answer with facts and where each came from. Ask me for a tip and I’ll say no, kindly.',
      },
    ],
    [],
  );
  useFirstVisitTour('news', tour);

  const markPaise = candles?.markPaise;
  const tipQuestion = `Which way will ${word(name)} go?`;

  return (
    <>
      <div className="mt-2 flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className={LABEL}>News and research</p>
          <h1 className="text-[28px] font-bold leading-[1.1] sm:text-[34px]">
            What moved it, and what&rsquo;s coming
          </h1>
          <p className="text-fg-2 mt-2 max-w-2xl text-[15px]">
            Headlines, the week&rsquo;s events and how each market usually behaves. Facts with their
            source and time. Never which way.
          </p>
        </div>
        <ShowMeAround />
      </div>

      <nav
        id="news-switch"
        aria-label="Choose a market"
        className="mt-4 flex gap-2 overflow-x-auto px-0.5 pb-1.5 [scrollbar-width:none]"
      >
        {markets.map((s) => {
          const on = s === symbol;
          const id = WEB_ID[s] ?? s.toLowerCase();
          return (
            <Link
              key={s}
              href={`/news/${id}`}
              aria-current={on ? 'page' : undefined}
              className={cn(
                'inline-flex min-h-11 flex-none items-center gap-2 rounded-full border py-1.5 pl-1.5 pr-3.5 text-sm font-semibold',
                on
                  ? 'border-fg bg-fg text-white'
                  : 'border-line-faint bg-raised text-fg hover:bg-hover',
              )}
            >
              <AssetMark symbol={id} className="size-[26px] rounded-full text-[10px]" />
              {news.names[s]}
            </Link>
          );
        })}
      </nav>

      <div className="mt-4 grid items-start gap-5 lg:grid-cols-[1.45fr_1fr]">
        <div className="flex min-w-0 flex-col gap-5">
          {/* T6: market context */}
          <section id="news-context" aria-label={`${name} now`} className={cn(CARD, 'shadow-lift')}>
            <div className="flex flex-wrap justify-between gap-4">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <span className={LABEL}>{name} · last 24 hours</span>
                  <Pill tone="neutral">Paper · not real money</Pill>
                </div>
                {markPaise === undefined ? null : (
                  <div className="mt-2">
                    <MoneyText paise={BigInt(markPaise)} size="lg" whole />
                    <span className="text-fg-3 ml-2 text-xs">a unit</span>
                  </div>
                )}
                <div className="mt-1.5 text-[15px] font-semibold">
                  {context === null ? (
                    <span className="text-fg-3 font-normal">Reading today&rsquo;s move…</span>
                  ) : (
                    <>
                      <Signed bps={context.move24hBps} /> ·{' '}
                      <MoneyText paise={BigInt(context.move24hBps) * 100n} signed whole />{' '}
                      <span className="text-fg-3 font-medium">on ₹10,000 of {word(name)}</span>
                    </>
                  )}
                </div>
                <Src>
                  Live prices
                  {candles !== null && now !== null
                    ? ` · updated ${istClock(new Date(now.getTime() - candles.priceAgeMs))} IST`
                    : ''}
                  {context?.shutNote ? ` · ${context.shutNote}` : ''}
                </Src>
              </div>
              <Link
                href={`/trade/chart/${webId}`}
                className="bg-accent hover:bg-accent-deep shadow-go inline-flex min-h-11 items-center self-start rounded-full px-5 text-sm font-semibold text-white"
              >
                Trade this
              </Link>
            </div>

            <div className="mt-4 grid gap-3 sm:grid-cols-2">
              <div id="news-next-event" className="bg-bg rounded-kisa px-4 py-3.5">
                <div className={LABEL}>Next scheduled event</div>
                {calendar === null ? (
                  <div className="text-fg-2 mt-1 text-sm">
                    The event calendar is not available right now.
                  </div>
                ) : nextEvent === null ? (
                  <div className="mt-1 text-[20px] font-bold leading-tight">
                    {now === null
                      ? '…'
                      : events.length === 0
                        ? 'Nothing entered yet'
                        : 'Nothing else this week'}
                  </div>
                ) : (
                  <>
                    <div className="mt-1 text-[20px] font-bold leading-tight">
                      {nextEvent.title}
                    </div>
                    <div className="text-fg-2 text-[13px]">
                      {istDayLabel(nextEvent.startsAt, now!).split(' · ')[0]},{' '}
                      {istClock(nextEvent.startsAt)} IST
                    </div>
                    <div className="num text-go text-sm font-semibold">
                      {countdown(nextEvent.startsAt, nowMs)}
                    </div>
                  </>
                )}
              </div>
              <div id="news-us" className="bg-bg rounded-kisa px-4 py-3.5">
                <div className={LABEL}>US market</div>
                {us === null ? (
                  <div className="text-fg-2 mt-1 text-sm">Not available right now.</div>
                ) : (
                  <>
                    <div className="mt-1 flex items-center text-[20px] font-bold leading-tight">
                      <span
                        aria-hidden="true"
                        className={cn(
                          'mr-2 inline-block size-2 rounded-full',
                          us.open ? 'bg-kisa ring-kisa-soft ring-[3px]' : 'bg-fg-3',
                        )}
                      />
                      {us.open ? 'Open' : 'Shut'}
                    </div>
                    {now === null ? null : (
                      <div className="text-fg-2 num text-[13px]">
                        New York {nyClock(now)} · India {istClock(now)}
                      </div>
                    )}
                    <div className="text-fg-3 text-xs">
                      {us.open
                        ? us.nextCloseAt
                          ? `Closes ${istClock(us.nextCloseAt)} IST`
                          : ''
                        : us.nextOpenAt
                          ? `Opens ${istClock(us.nextOpenAt)} IST${countdown(us.nextOpenAt, nowMs) ? `, ${countdown(us.nextOpenAt, nowMs)}` : ''}`
                          : ''}
                      {isUs ? '' : `. ${name} trades round the clock here.`}
                    </div>
                  </>
                )}
              </div>
            </div>
            {calendar?.staleNote ? <Src>{calendar.staleNote}</Src> : null}

            {/* A Kisa note when he holds this market into a scheduled event (within a day). */}
            {held !== null &&
            !later &&
            nextEvent !== null &&
            nowMs !== null &&
            Date.parse(nextEvent.startsAt) - nowMs <= 86_400_000 ? (
              <div
                id="news-nudge"
                role="note"
                className="border-warn-line bg-warn-bg rounded-kisa mt-4 flex gap-3 border px-4 py-3"
              >
                <KisaFace size={28} mood="oh" />
                <div className="min-w-0">
                  <b>
                    Your {word(name)} trade is open and {nextEvent.title} is due{' '}
                    {countdown(nextEvent.startsAt, nowMs)}.
                  </b>
                  <ul className="text-fg-2 mt-1 list-disc pl-4 text-[13px]">
                    {(() => {
                      const r = reactions.find((x) => nextEvent.kind === x.kind)?.after1h;
                      return r?.lowPct && r.highPct ? (
                        <li>
                          {name} moved {absPct(r.lowPct)}% to {absPct(r.highPct)}% in the hour after
                          past releases
                        </li>
                      ) : null;
                    })()}
                    <li>
                      {held.protected
                        ? 'Your stop is in place, watching the live mark price'
                        : 'This trade has no working stop right now'}
                    </li>
                    <li>In a fast move a stop can fill a little worse than its price</li>
                  </ul>
                  <div className="mt-2 flex flex-wrap items-center gap-2">
                    <Link
                      href="/positions"
                      className="bg-fg inline-flex min-h-9 items-center rounded-full px-3.5 text-[13px] font-semibold text-white"
                    >
                      See my trade
                    </Link>
                    <button
                      type="button"
                      onClick={() => setLaterFor(symbol)}
                      className="border-line-faint bg-raised inline-flex min-h-9 items-center rounded-full border px-3.5 text-[13px] font-semibold"
                    >
                      Later
                    </button>
                  </div>
                </div>
              </div>
            ) : null}

            {candles === null ? null : (
              <details className="border-line group mt-4 border-t">
                <summary className="text-fg-2 flex min-h-11 cursor-pointer list-none items-center justify-between text-sm font-semibold [&::-webkit-details-marker]:hidden">
                  In dollars
                  <span aria-hidden="true" className="text-fg-3 text-lg group-open:hidden">
                    +
                  </span>
                  <span aria-hidden="true" className="text-fg-3 hidden text-lg group-open:inline">
                    −
                  </span>
                </summary>
                <dl className="mb-1 grid grid-cols-[1fr_auto] gap-x-3 gap-y-1.5 text-sm">
                  <dt className="text-fg-2">Price in dollars</dt>
                  <dd className="num m-0 text-right font-semibold">${candles.markPrice}</dd>
                  {context === null ? null : (
                    <>
                      <dt className="text-fg-2">Move, last 24 hours</dt>
                      <dd className="num m-0 text-right font-semibold">
                        {formatBps(context.move24hBps)}
                      </dd>
                    </>
                  )}
                </dl>
              </details>
            )}
          </section>

          {/* T9: ask Kisa */}
          <Card id="news-ask" title="Ask Kisa" aside="Answers are facts with a source and a time">
            <KisaChat
              key={symbol}
              className="-m-4"
              placeholder={`Ask about ${word(name)}…`}
              suggestions={[
                `Why did ${word(name)} move today?`,
                'What is coming this week?',
                `Is ${word(name)} open right now?`,
                tipQuestion,
              ]}
            />
          </Card>

          {/* What happened around this move */}
          <Card id="news-move" title="What happened around this move" aside="Last 24 hours · IST">
            <p className="text-fg-2 text-[13px]">
              Tap any point on the line to see the headlines from around that time. Dots mark a
              headline.
            </p>
            {candlesError && candles === null ? (
              <p className="text-fg-2 mt-3 text-sm">
                There is no live price line for this right now.
              </p>
            ) : candles === null ? (
              <p className="text-fg-3 mt-3 text-sm">Drawing the line…</p>
            ) : (
              <MoveChart candles={candles.candles} headlines={headlines} />
            )}
            <Src>Price: live prices, every 5 minutes. Headlines: publishers via GDELT.</Src>
          </Card>

          {/* T5: headlines */}
          <Card id="news-headlines" title={`${name} headlines`} aside="Headlines and links only">
            {news.updatedNote[symbol] ? <Src>{news.updatedNote[symbol]}</Src> : null}
            {headlines.length === 0 ? (
              <p className="text-fg-2 text-sm">
                {news.empty[symbol] ?? 'No new headlines in the last 48 hours.'}
              </p>
            ) : (
              <ul aria-label="Headlines">
                {headlines.map((r) => {
                  const move = r.moveRupeesOn10k?.value;
                  const pct = r.moveSincePct?.value;
                  const down = pct !== undefined && pct.startsWith('-');
                  return (
                    <li key={r.ref} className="border-line border-b px-0.5 py-3.5 last:border-b-0">
                      <div className="text-fg-3 text-xs">
                        {r.domain} via GDELT · {r.published.value}
                      </div>
                      <a
                        href={r.url}
                        target="_blank"
                        rel="noopener noreferrer nofollow"
                        className="hover:text-go mt-0.5 block text-base font-semibold leading-snug"
                      >
                        {r.title}
                      </a>
                      <div className="mt-2 flex flex-wrap items-center justify-between gap-2.5">
                        <span className="text-[13px] font-semibold">
                          <span className="text-fg-3 font-medium">Since then</span>{' '}
                          {move !== undefined && pct !== undefined ? (
                            <span className={down ? 'text-down' : 'text-up'}>
                              <span aria-hidden="true">{down ? '▼' : '▲'}</span>
                              {absPct(pct)}% · <MoneyText paise={BigInt(move)} signed whole />{' '}
                              <span className="text-fg-3 font-medium">on ₹10,000</span>
                            </span>
                          ) : (
                            <span className="text-fg-3 font-medium">not available</span>
                          )}
                          {r.stalePriceNote ? (
                            <span className="text-fg-3 font-medium"> · {r.stalePriceNote}</span>
                          ) : null}
                        </span>
                        <Link
                          href={r.tradeRoute}
                          className="border-line-faint hover:border-go hover:text-go inline-flex min-h-9 items-center rounded-full border px-3.5 text-[13px] font-semibold"
                        >
                          Trade this
                        </Link>
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}
            <p className="text-fg-3 mt-2.5 text-xs">
              We show the headline and link to the publisher. {news.caption}: &ldquo;since
              then&rdquo; is the price change from the headline&rsquo;s time to now, on ₹10,000.
            </p>
          </Card>
        </div>

        <div className="flex min-w-0 flex-col gap-5">
          {/* T6: the week */}
          <Card
            id="calendar"
            className="scroll-mt-24"
            title="This week"
            aside="Picked by hand · times in IST"
          >
            {calendar === null ? (
              <p className="text-fg-2 text-sm">The event calendar is not available right now.</p>
            ) : events.length === 0 ? (
              <p className="text-fg-2 text-sm">
                Nothing has been entered for this week yet. That does not mean it is a quiet week:
                we add events by hand, and this list is not finished.
              </p>
            ) : now === null ? (
              <p className="text-fg-3 text-sm">Reading the week…</p>
            ) : (
              byIstDay(events).map(([day, list]) => (
                <div key={day} className="mt-3 first:mt-0">
                  <div className={cn(LABEL, 'mb-1')}>{istDayLabel(list[0]!.startsAt, now)}</div>
                  {list.map((e) => {
                    const st = states?.get(e.id);
                    return (
                      <div
                        key={e.id}
                        className={cn(
                          'border-line grid grid-cols-[68px_1fr_auto] items-center gap-2.5 border-b border-dashed py-2 text-sm',
                          st?.past && 'opacity-45',
                          !st?.past && st?.other && 'opacity-55',
                          st?.next && 'bg-info-bg -mx-2.5 rounded-[10px] border-transparent px-2.5',
                        )}
                      >
                        <span className="num text-fg-2 font-semibold">{istClock(e.startsAt)}</span>
                        <span>
                          {e.title}
                          {st?.next ? (
                            <span className="text-go block text-xs font-semibold">
                              Next for {name} · {countdown(e.startsAt, nowMs)}
                            </span>
                          ) : null}
                          {e.sourceNote ? (
                            <span className="text-fg-3 block text-xs">
                              {e.sourceUrl ? (
                                <a
                                  href={e.sourceUrl}
                                  target="_blank"
                                  rel="noopener noreferrer nofollow"
                                  className="hover:text-link"
                                >
                                  {e.sourceNote}
                                </a>
                              ) : (
                                e.sourceNote
                              )}
                            </span>
                          ) : null}
                        </span>
                        <span className="flex gap-0.5">
                          {[...new Set(e.instruments)].map((s) => (
                            <span key={s} title={news.names[s] ?? s}>
                              <AssetMark
                                symbol={WEB_ID[s] ?? s.toLowerCase()}
                                className="size-[22px] rounded-lg text-[9px]"
                              />
                            </span>
                          ))}
                        </span>
                      </div>
                    );
                  })}
                </div>
              ))
            )}
          </Card>

          {/* T9: how it behaves */}
          <Card id="news-behaves" title={`How ${word(name)} behaves`} aside="From our own data">
            {research === null ? (
              <p className="text-fg-2 text-sm">
                {researchError ?? 'Research is not available right now.'}
              </p>
            ) : behaves === null ? (
              <p className="text-fg-2 text-sm">
                {behavesPanel?.note ?? 'Not available right now.'}
              </p>
            ) : (
              <>
                {behaves.typicalDayPct ? (
                  <Stat
                    label="Typical day’s move"
                    sub="The middle of recent days, either way"
                    value={
                      <>
                        <MoneyText
                          paise={pctOn10kPaise(absPct(behaves.typicalDayPct.pct)) ?? 0n}
                          whole
                        />
                        <span className="text-fg-3 block font-sans text-xs font-medium">
                          {absPct(behaves.typicalDayPct.pct)}% on ₹10,000
                        </span>
                      </>
                    }
                    src={prettyStamp(behaves.typicalDayPct.stamp.stamp)}
                  />
                ) : null}
                {behaves.fundingPerDayOn10k ? (
                  <Stat
                    label="Funding now"
                    sub={
                      behaves.fundingPerDayOn10k.paise >= 0n
                        ? 'Trades that are up pay it; down trades receive it'
                        : 'Trades that are down pay it; up trades receive it'
                    }
                    value={
                      <>
                        <MoneyText
                          paise={
                            behaves.fundingPerDayOn10k.paise < 0n
                              ? -behaves.fundingPerDayOn10k.paise
                              : behaves.fundingPerDayOn10k.paise
                          }
                        />{' '}
                        a day
                        <span className="text-fg-3 block font-sans text-xs font-medium">
                          on ₹10,000
                        </span>
                      </>
                    }
                    src={prettyStamp(behaves.fundingPerDayOn10k.stamp.stamp)}
                  />
                ) : null}
                {behaves.fundingPerDayOn10k === null || behaves.openInterest === null ? (
                  <p className="text-fg-3 border-line border-t py-3 text-xs">
                    {behaves.fundingPerDayOn10k === null && behaves.openInterest === null
                      ? 'Funding and open trades are not available right now.'
                      : behaves.fundingPerDayOn10k === null
                        ? 'Funding is not available right now.'
                        : 'Open trades are not available right now.'}
                  </p>
                ) : null}
                {behaves.openInterest ? (
                  <Stat
                    label="Open trades, everyone"
                    sub="Open interest at the mark"
                    value={
                      <>
                        <MoneyText paise={behaves.openInterest.paise} whole />
                        {behaves.openInterestWeekAgo ? (
                          <span className="text-fg-3 block font-sans text-xs font-medium">
                            a week ago <MoneyText paise={behaves.openInterestWeekAgo.paise} whole />
                          </span>
                        ) : null}
                      </>
                    }
                    src={prettyStamp(behaves.openInterest.stamp.stamp)}
                    last
                  />
                ) : null}
              </>
            )}

            {reactions.length === 0 ? null : (
              <div className="mt-4">
                {reactions.map((r) => {
                  const h = r.after1h;
                  const label = EVENT_KIND_WORDS[r.kind] ?? r.kind;
                  return (
                    <div key={r.kind} className="mt-3 first:mt-0">
                      <div className={LABEL}>After past {label} releases</div>
                      <div className="text-fg-3 mt-0.5 text-xs">
                        Size of the move in the hour after, either way
                      </div>
                      {h?.medianPct && h.lowPct && h.highPct ? (
                        <>
                          <Range label="Smallest" pct={absPct(h.lowPct)} max={absPct(h.highPct)} />
                          <Range label="Middle" pct={absPct(h.medianPct)} max={absPct(h.highPct)} />
                          <Range label="Largest" pct={absPct(h.highPct)} max={absPct(h.highPct)} />
                          <Src>
                            {h.events} past events
                            {h.pastTypicalStop !== undefined
                              ? ` · ${h.pastTypicalStop} went past a typical stop`
                              : ''}
                            {h.stamp ? ` · ${prettyStamp(h.stamp.stamp)}` : ''} · on ₹10,000
                          </Src>
                        </>
                      ) : (
                        <p className="text-fg-2 mt-1 text-[13px]">
                          {h?.note ?? r.note ?? 'Not enough past events'}
                        </p>
                      )}
                    </div>
                  );
                })}
              </div>
            )}

            {macro.length === 0 ? null : (
              <details className="border-line group mt-4 border-t">
                <summary className="text-fg-2 flex min-h-11 cursor-pointer list-none items-center justify-between text-sm font-semibold [&::-webkit-details-marker]:hidden">
                  Rates and the economy
                  <span aria-hidden="true" className="text-fg-3 text-lg">
                    +
                  </span>
                </summary>
                <dl className="mb-1 grid grid-cols-[1fr_auto] gap-x-3 gap-y-1.5 text-sm">
                  {macro.map((m) => (
                    <div key={m.id} className="contents">
                      <dt className="text-fg-2">
                        {m.title}
                        <span className="text-fg-3 block text-xs">
                          {prettyStamp(m.latest.stamp)}
                        </span>
                      </dt>
                      <dd className="num m-0 text-right font-semibold">
                        {m.latest.value}
                        {m.change1m ? (
                          <span className="text-fg-3 block text-xs font-medium">
                            {m.change1m.value} in a month
                          </span>
                        ) : null}
                      </dd>
                    </div>
                  ))}
                </dl>
                {macroPanel?.note ? <Src>{macroPanel.note}</Src> : null}
              </details>
            )}
          </Card>

          {/* T9: filings and earnings */}
          {filings === null || (!isUs && filings.filings.length === 0) ? null : (
            <Card
              id="news-filings"
              title="Filings and earnings"
              aside={filingsPanel?.note ?? undefined}
            >
              {[
                ['Next earnings', filings.next],
                ['Last earnings', filings.last],
              ].map(([label, item]) =>
                item === null || typeof item === 'string' ? null : (
                  <div
                    key={label as string}
                    className="border-line grid grid-cols-[1fr_auto] gap-x-3 gap-y-0.5 border-b py-2.5 text-sm"
                  >
                    <b>{label as string}</b>
                    <Pill tone="warning">Earnings</Pill>
                    {'note' in item ? (
                      <span className="text-fg-2 col-span-2 text-[13px]">{item.note}</span>
                    ) : (
                      <>
                        <span className="text-fg-2 text-[13px]">
                          {item.title} · {item.when.value}
                        </span>
                        <span className="text-fg-3 text-right text-xs">{item.when.source}</span>
                      </>
                    )}
                  </div>
                ),
              )}
              {filings.filings.map((f) => (
                <div
                  key={`${f.form}-${f.filed.value}`}
                  className="border-line grid grid-cols-[1fr_auto] gap-x-3 gap-y-0.5 border-b py-2.5 text-sm last:border-b-0"
                >
                  <b>{f.form}</b>
                  <Pill tone="neutral">Filing</Pill>
                  <span className="text-fg-2 text-[13px]">Filed {f.filed.value}</span>
                  <span className="text-fg-3 text-right text-xs">
                    {f.filed.sourceUrl ? (
                      <a
                        href={f.filed.sourceUrl}
                        target="_blank"
                        rel="noopener noreferrer nofollow"
                        className="hover:text-link"
                      >
                        {f.filed.source}
                      </a>
                    ) : (
                      f.filed.source
                    )}
                  </span>
                </div>
              ))}
            </Card>
          )}
        </div>
      </div>
    </>
  );
}

function Stat({
  label,
  sub,
  value,
  src,
  last = false,
}: {
  label: string;
  sub: string;
  value: ReactNode;
  src: string;
  last?: boolean;
}) {
  return (
    <div
      className={cn(
        'grid grid-cols-[1fr_auto] gap-x-3 gap-y-1 py-3',
        !last && 'border-line border-b',
      )}
    >
      <span className="text-sm">
        {label}
        <span className="text-fg-3 block text-xs">{sub}</span>
      </span>
      <span className="font-display text-right text-[20px] font-bold tracking-tight">{value}</span>
      <span className="text-fg-3 col-span-2 text-xs">{src}</span>
    </div>
  );
}

/** One bar of the past-reactions range, its width relative to the largest. */
function Range({ label, pct, max }: { label: string; pct: string; max: string }) {
  // Widths are a picture of relative size; the figures beside them are exact.
  const width = Number(max) > 0 ? Math.min(100, (Number(pct) / Number(max)) * 100) : 0;
  return (
    <div className="mt-2 grid grid-cols-[80px_1fr_72px] items-center gap-2.5 text-[13px]">
      <span className="text-fg-2">{label}</span>
      <span className="bg-paper-2 h-2 overflow-hidden rounded-full">
        <i className="bg-fg-2 block h-full rounded-full" style={{ width: `${width}%` }} />
      </span>
      <b className="text-right">
        <MoneyText paise={pctOn10kPaise(pct) ?? 0n} whole />
      </b>
    </div>
  );
}
