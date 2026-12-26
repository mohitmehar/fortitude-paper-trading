'use client';

import Link from 'next/link';
import { useEffect, useState, useSyncExternalStore, type ReactNode } from 'react';

import { MoneyText } from '@fortitude/ui';

import { KisaFace } from '@/components/kisa';
import { fetchNews } from '@/lib/api/browser';
import type { NewsRow } from '@/lib/api/decode/news';
import { countdown } from '@/lib/chart/countdown';
import type { MarketContextResponse } from '@/lib/contracts';
import { formatBps } from '@/lib/format';
import { useNow } from '@/lib/use-now';

/**
 * Kisa on the chart (T6, T12): the "before you place it" note about the next
 * scheduled event, and the "What's happening" card under the trade panel.
 *
 * Real data only. The event comes from the curated calendar (market context's
 * `nextEvent`), the move from market context, and the headlines from
 * `GET /v1/news`. Each part is hidden when its source has nothing, and the card
 * is hidden when no part has anything. Nothing here names a direction or says
 * an event or a headline will move a price.
 *
 * The design's "your last 3 trades into CPI hit their stops" needs the api's
 * "trading into an event" nudge pattern, which is not built yet, so that line
 * is not shown.
 */

/**
 * How close an event must be for the note to appear. Assumption: a day, so a
 * short hold can still be open when it lands. Owner can change it.
 */
export const EVENT_NOTE_WITHIN_HOURS = 24;

const FEWER_KEY = 'fortitude.fewer.event-note';

/** The "before you place it" note, once a side is picked and an event is near. */
export function EventNote({
  context,
  onCancel,
}: {
  context: MarketContextResponse | null;
  onCancel: () => void;
}) {
  const now = useNow();
  const [dismissed, setDismissed] = useState<string | null>(null);
  const [fewerHere, setFewerHere] = useState(false);
  const fewerStored = useSyncExternalStore(subscribeStorage, readFewer, () => false);

  const event = context?.nextEvent ?? null;
  if (event === null || fewerHere || fewerStored) return null;
  if (event.inHours > EVENT_NOTE_WITHIN_HOURS) return null;
  const key = `${event.name}:${event.at}`;
  if (dismissed === key) return null;
  const left = countdown(event.startsAt, now);

  // Not the shared `Nudge`: its "Wait 30 minutes" holds a saved card on the
  // server, and this note sits on a preview that has none. Soft, as every
  // nudge is: nothing here blocks the Review button.
  return (
    <section
      aria-label="Before you place it"
      className="rounded-kisa border-warn-line bg-raised flex items-start gap-3 border bg-[linear-gradient(180deg,#fff,#fffaf0)] px-3.5 py-3 text-sm"
    >
      <KisaFace size={28} mood="oh" className="mt-0.5 shrink-0" />
      <div className="flex min-w-0 flex-1 flex-col gap-1.5">
        <p className="text-amber text-xs font-semibold uppercase tracking-[0.08em]">
          Before you place it
        </p>
        <p className="text-fg font-medium leading-snug">
          {event.name} is out {left ?? 'soon'} ({event.at}). Prices can jump around scheduled news,
          and a stop can fill worse on a jump.
        </p>
        <p className="text-fg-3 text-xs">From the economic calendar. Facts, not a forecast.</p>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => setDismissed(key)}
            className="rounded-control border-line-strong text-fg hover:bg-hover min-h-11 border px-3.5 text-[13px] font-medium"
          >
            Go ahead
          </button>
          <button
            type="button"
            onClick={onCancel}
            className="rounded-control border-line-strong text-fg-2 hover:text-fg min-h-11 border px-3.5 text-[13px] font-medium"
          >
            Clear the lines
          </button>
          <button
            type="button"
            onClick={() => {
              try {
                window.localStorage.setItem(FEWER_KEY, '1');
              } catch {
                // Storage refused: hidden on this page only.
              }
              setFewerHere(true);
            }}
            className="text-link hover:text-link-hover min-h-11 px-1 text-[13px] font-medium"
          >
            Fewer tips like this
          </button>
        </div>
      </div>
    </section>
  );
}

function readFewer(): boolean {
  try {
    return window.localStorage.getItem(FEWER_KEY) === '1';
  } catch {
    return false;
  }
}

function subscribeStorage(onChange: () => void): () => void {
  window.addEventListener('storage', onChange);
  return () => window.removeEventListener('storage', onChange);
}

/** "Kisa · What's happening": the move, the next event and recent headlines. */
export function WhatsHappening({
  instrument,
  context,
  typicalMovePaise,
}: {
  instrument: string;
  context: MarketContextResponse | null;
  /** One day's typical move in rupees a unit, from the candles route. */
  typicalMovePaise?: string;
}) {
  const now = useNow();
  const [headlines, setHeadlines] = useState<NewsRow[]>([]);

  useEffect(() => {
    let live = true;
    fetchNews()
      .then((news) => {
        if (!live) return;
        setHeadlines(
          news.rows
            .filter((r) => r.tradeRoute.split('?')[0] === `/trade/chart/${instrument}`)
            .slice(0, 3),
        );
      })
      .catch(() => {
        if (live) setHeadlines([]);
      });
    return () => {
      live = false;
    };
  }, [instrument]);

  const facts: { id: string; node: ReactNode }[] = [];
  if (context !== null) {
    const down = context.move24hBps < 0;
    facts.push({
      id: 'move',
      node: (
        <>
          Over the last 24 hours it moved{' '}
          <b className={down ? 'text-down' : 'text-up'}>
            {context.move24hPaise === undefined ? null : (
              <>
                {down ? '−' : '+'}
                <MoneyText paise={context.move24hPaise.replace(/^-/, '')} whole /> a unit,{' '}
              </>
            )}
            {formatBps(context.move24hBps)}
          </b>
          .
        </>
      ),
    });
    if (typicalMovePaise !== undefined) {
      facts.push({
        id: 'wiggle',
        node: (
          <>
            A normal day moves about{' '}
            <b>
              <MoneyText paise={typicalMovePaise} whole />
            </b>{' '}
            a unit from its high to its low.
          </>
        ),
      });
    }
    if (context.nextEvent !== null) {
      const left = countdown(context.nextEvent.startsAt, now);
      facts.push({
        id: 'event',
        node: (
          <>
            Next on the calendar: <b>{context.nextEvent.name}</b>, {context.nextEvent.at}
            {left === null ? '' : ` (${left})`}.
          </>
        ),
      });
    }
    if (!context.marketOpen && context.shutNote !== undefined) {
      facts.push({ id: 'shut', node: <>The market is shut. {context.shutNote}</> });
    }
  }

  if (facts.length === 0 && headlines.length === 0) return null;

  return (
    <section
      aria-label="What's happening"
      className="rounded-card border-line-strong bg-raised shadow-card flex flex-col gap-3 border p-4"
    >
      <div className="flex items-center gap-2.5">
        <KisaFace size={26} />
        <h2 className="text-fg-3 text-xs font-semibold uppercase tracking-[0.08em]">
          Kisa · What&rsquo;s happening
        </h2>
      </div>
      {facts.length === 0 ? null : (
        <ul className="text-fg-2 flex flex-col gap-1.5 text-[13px] leading-snug">
          {facts.map((f) => (
            <li key={f.id}>{f.node}</li>
          ))}
        </ul>
      )}
      {headlines.length === 0 ? null : (
        <div className="flex flex-col gap-1.5">
          <h3 className="text-fg-3 text-xs font-semibold">Recent headlines</h3>
          <ul className="flex flex-col gap-1.5 text-[13px] leading-snug">
            {headlines.map((h) => (
              <li key={h.ref}>
                <a
                  href={h.url}
                  target="_blank"
                  rel="noopener noreferrer nofollow"
                  className="text-link hover:text-link-hover"
                >
                  {h.title}
                </a>{' '}
                <span className="text-fg-3 text-xs">
                  {h.domain} · {h.published.value}
                </span>
              </li>
            ))}
          </ul>
          <Link
            href="/news"
            className="text-link hover:text-link-hover inline-flex min-h-11 items-center text-[13px] font-medium"
          >
            All headlines
          </Link>
        </div>
      )}
      <p className="text-fg-3 text-xs">
        Facts, not a forecast. Nothing here says which way to trade.
      </p>
    </section>
  );
}
