'use client';

import { useEffect, useState } from 'react';

import { fetchMarketContext } from '@/lib/api/browser';
import type { MarketContextResponse } from '@/lib/contracts';
import { countdown } from '@/lib/chart/countdown';
import { useNow } from '@/lib/use-now';
import { pollWhileVisible } from '@/lib/visible';

/**
 * Market context (T6), the strip above the chart in the design: today's move,
 * the next scheduled event in IST, and whether the market is open.
 *
 * Tone is facts only. Nothing here says an event will move a price, which is
 * D6's rule and the reason the line reads "next scheduled" rather than
 * anything else. The countdown runs from the start time the server sent, and
 * the US market line shows only when the server sends one.
 */
/** The market context for one instrument, refreshed every 15 seconds. */
export function useMarketContext(instrument: string): MarketContextResponse | null {
  const [context, setContext] = useState<MarketContextResponse | null>(null);
  useEffect(() => {
    let live = true;
    const load = () => {
      fetchMarketContext(instrument)
        .then((data) => {
          if (live) setContext(data);
        })
        .catch(() => undefined);
    };
    load();
    const stop = pollWhileVisible(load, 15_000);
    return () => {
      live = false;
      stop();
    };
  }, [instrument]);
  // A switch never shows another instrument's context for a moment.
  return context !== null && context.instrument === instrument ? context : null;
}

export function MarketContextStrip({
  context,
  className = '',
}: {
  context: MarketContextResponse | null;
  className?: string;
}) {
  const now = useNow();

  if (context === null) {
    return (
      <section
        aria-label="Market context"
        className={`rounded-kisa border-line-strong bg-raised text-fg-3 border px-4 py-3 text-[13px] ${className}`}
      >
        Loading market context…
      </section>
    );
  }

  return (
    <section
      aria-label="Market context"
      className={`rounded-kisa border-line-strong bg-raised max-[47.5rem]:gap-x-4 flex flex-wrap items-center gap-x-6 gap-y-1 border px-4 py-2.5 text-[13px] ${className}`}
    >
      <h2 className="sr-only">{context.name}</h2>
      <p className="flex items-baseline gap-2">
        <span className="text-fg-3 text-xs font-semibold uppercase tracking-[0.06em]">
          Next scheduled
        </span>
        {context.nextEvent === null ? (
          <span className="text-fg-2">No scheduled event entered</span>
        ) : (
          <b className="text-fg">
            {context.nextEvent.name} <span className="num text-fg-2">{context.nextEvent.at}</span>
            {countdown(context.nextEvent.startsAt, now) === null ? null : (
              <span className="num text-fg-2 font-normal">
                {' '}
                · {countdown(context.nextEvent.startsAt, now)}
              </span>
            )}
          </b>
        )}
      </p>
      <p className="flex items-center gap-2">
        <span
          aria-hidden="true"
          className={`size-2 rounded-full ${context.marketOpen ? 'bg-gain' : 'bg-amber-bright'}`}
        />
        <span className="text-fg-3 text-xs font-semibold uppercase tracking-[0.06em]">Market</span>
        <b className="text-fg">{context.marketOpen ? 'Open' : 'Shut'}</b>
        {context.shutNote === undefined ? null : (
          <span className="text-amber">{context.shutNote}</span>
        )}
      </p>
      {context.usMarket === undefined ? null : (
        <p className="flex items-center gap-2">
          <span
            aria-hidden="true"
            className={`size-2 rounded-full ${context.usMarket.open ? 'bg-gain' : 'bg-amber-bright'}`}
          />
          <span className="text-fg-3 text-xs font-semibold uppercase tracking-[0.06em]">
            US market
          </span>
          <b className="text-fg">{context.usMarket.open ? 'Open' : 'Shut'}</b>
          {(() => {
            const us = context.usMarket;
            const next = countdown(us.open ? us.nextCloseAt : us.nextOpenAt, now);
            return next === null ? null : (
              <span className="num text-fg-2">
                {us.open ? 'closes' : 'opens'} {next}
              </span>
            );
          })()}
        </p>
      )}
      {context.calendarNote === undefined ? null : (
        <span className="text-fg-3 text-xs sm:ml-auto">{context.calendarNote}</span>
      )}
    </section>
  );
}
