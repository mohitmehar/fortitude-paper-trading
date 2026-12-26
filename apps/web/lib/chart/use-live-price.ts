'use client';

import { useEffect, useState } from 'react';

import { fetchLivePrice } from '../api/browser';
import type { LivePriceResponse } from '../contracts';
import { pollWhileVisible } from '../visible';

/**
 * Assumption (platform review, 26 Nov 2026): how often the chart asks for the
 * live price. The engine stores one every 2 s; every read is a web function
 * call, so 5 s keeps the right edge current at less than half the cost.
 */
export const LIVE_PRICE_POLL_MS = 5_000;

/** A live price and when it was true, in seconds since the epoch (UTC). */
export interface LivePrice extends LivePriceResponse {
  atSeconds: number;
}

/**
 * Polls the live price for one instrument while the tab is visible. Nothing is
 * read while it is hidden, and the first read on coming back is immediate. A
 * failed read keeps the last good price, its age growing, so it reads as stale.
 */
export function useLivePrice(symbol: string, enabled: boolean): LivePrice | null {
  const [price, setPrice] = useState<LivePrice | null>(null);

  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    const read = () => {
      fetchLivePrice(symbol).then(
        (data) => {
          if (cancelled || data.symbol !== symbol) return;
          setPrice({ ...data, atSeconds: (Date.now() - data.priceAgeMs) / 1000 });
        },
        () => {
          // Keep the last good price, aged honestly, so a feed that stops
          // answering turns the chart stale instead of looking live.
          if (cancelled) return;
          setPrice((prev) =>
            prev === null ? prev : { ...prev, priceAgeMs: Date.now() - prev.atSeconds * 1000 },
          );
        },
      );
    };
    const stop = pollWhileVisible(read, LIVE_PRICE_POLL_MS);
    return () => {
      cancelled = true;
      stop();
    };
  }, [symbol, enabled]);

  return price !== null && price.symbol === symbol ? price : null;
}
