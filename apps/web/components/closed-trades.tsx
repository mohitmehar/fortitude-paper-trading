'use client';

import Link from 'next/link';
import { useState } from 'react';

import { MoneyText } from '@fortitude/ui';

import type { ClosedTrade } from '../lib/api/decode/closed';
import { istWhen } from '../lib/ist-format';
import { useNow } from '../lib/use-now';

/**
 * What closed, with the rupee result of each (Positions).
 *
 * Read from the server (`GET /v1/trades/closed`) on every render, so the list
 * and the receipt are the same on every device and survive a cleared browser.
 * The result is the api's `net_paise` (its one result formula: the price move
 * less every fee, its GST and funding) and the reason is the api's own
 * sentence; nothing is worked out here. The newest trade is shown as a
 * receipt for the first two minutes after it closed.
 */

const FRESH_MS = 120_000;

function Result({ paise }: { paise: number }) {
  const zero = Math.abs(paise) < 50;
  return (
    <MoneyText
      paise={zero ? '0' : String(paise)}
      whole
      signed={!zero}
      tone={zero ? 'default' : paise < 0 ? 'down' : 'up'}
      className="whitespace-nowrap font-semibold"
    />
  );
}

function verdict(paise: number): string {
  if (Math.abs(paise) < 50) return 'Closed with no gain or loss.';
  return paise < 0 ? 'Closed at a loss.' : 'Closed at a gain.';
}

export function ClosedTrades({
  part,
  trades,
}: {
  part: 'receipt' | 'history';
  /** Newest first, from the api. Null when it could not be read: then nothing is drawn. */
  trades: readonly ClosedTrade[] | null;
}) {
  const now = useNow();
  const [open, setOpen] = useState(false);
  if (trades === null || trades.length === 0) return null;
  const [latest, ...older] = trades;
  const fresh = now !== null && now - Date.parse(latest.closedAt) < FRESH_MS;
  const history = fresh ? older : trades;
  if (part === 'receipt' && !fresh) return null;
  if (part === 'history' && history.length === 0) return null;
  return (
    <section
      aria-label={part === 'receipt' ? 'Closing receipt' : 'Closed trades'}
      className={part === 'receipt' ? 'mb-6' : 'mt-8'}
    >
      {part === 'receipt' ? (
        <div
          role="status"
          data-part="closing-receipt"
          className="rounded-card border-line-strong bg-raised shadow-card animate-rise mb-4 border p-5"
        >
          <span className="text-fg-3 text-xs font-semibold uppercase tracking-[0.06em]">
            Just closed
          </span>
          <p className="font-display mt-1 text-xl font-bold">
            {latest.name}, {latest.direction}: <Result paise={latest.netPaise} />
          </p>
          <p className="text-fg-2 mt-1 text-[13px]">
            {verdict(latest.netPaise)} {latest.whyClosed}
          </p>
        </div>
      ) : (
        <>
          <h2 className="text-fg-3 mb-2 text-xs font-semibold uppercase tracking-[0.06em]">
            Closed
          </h2>
          <ul className="divide-line rounded-card border-line-strong bg-raised divide-y border">
            {history.slice(0, open ? history.length : 5).map((t) => (
              <li
                key={t.tradeId}
                className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 px-4 py-2.5"
              >
                <span className="text-sm">
                  <b className="font-semibold">
                    {t.name}, {t.direction}
                  </b>
                  <span className="text-fg-3 block text-[13px]">
                    {istWhen(t.closedAt)} · {t.whyClosed}
                  </span>
                </span>
                <span className="flex items-center gap-3 text-sm">
                  <Result paise={t.netPaise} />
                  {t.orderId === '' ? null : (
                    <Link
                      href={`/orders/${encodeURIComponent(t.orderId)}/why`}
                      prefetch={false}
                      className="text-link hover:text-link-hover inline-flex min-h-11 items-center text-[13px] font-semibold"
                    >
                      Why →
                    </Link>
                  )}
                </span>
              </li>
            ))}
          </ul>
          {history.length > 5 && !open ? (
            <p className="text-fg-3 mt-2 text-xs">
              <button type="button" onClick={() => setOpen(true)} className="text-link">
                Show all
              </button>
            </p>
          ) : null}
        </>
      )}
    </section>
  );
}
