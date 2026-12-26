'use client';

import { usePathname } from 'next/navigation';
import { useEffect, useRef, useState } from 'react';

import { MoneyText } from '@fortitude/ui';

import { ACCOUNT_CHANGED } from '@/components/shell-live';
import { fetchAccount } from '@/lib/api/browser';
import { pollWhileVisible } from '@/lib/visible';

export interface BalanceFigures {
  freePaise: bigint;
  totalPaise: bigint;
}

/** How often an open screen reads the wallet again. Assumption: a build default. */
export const BALANCE_REFRESH_MS = 30_000;

/**
 * The header's money pill: `Free ₹21,000 of ₹25,000`, the free figure bold.
 *
 * The first figures come from the server (`ShellBalance`). A layout is not
 * re-rendered when he moves between screens, so the pill reads
 * `/api/v1/account` again on every new screen, when the tab comes back into
 * view and every {@link BALANCE_REFRESH_MS}; a trade he just placed shows up
 * without a reload. A read that fails takes the pill away rather than leaving
 * a figure that may be out of date.
 */
export function BalancePill({
  initial,
  live = false,
}: {
  initial: BalanceFigures | null;
  /** Read the api again from the browser. Off for the fixture frame. */
  live?: boolean;
}) {
  const pathname = usePathname();
  const [figures, setFigures] = useState(initial);
  const first = useRef(true);

  useEffect(() => {
    if (!live) return;
    let cancelled = false;
    const read = () => {
      fetchAccount().then(
        (view) => {
          if (cancelled) return;
          setFigures(view ? { freePaise: view.freePaise, totalPaise: view.equityPaise } : null);
        },
        () => {
          if (!cancelled) setFigures(null);
        },
      );
    };
    // The server just read it for the first screen; read again on the next.
    if (first.current) first.current = false;
    else read();
    const stop = pollWhileVisible(read, BALANCE_REFRESH_MS);
    window.addEventListener(ACCOUNT_CHANGED, read);
    return () => {
      cancelled = true;
      stop();
      window.removeEventListener(ACCOUNT_CHANGED, read);
    };
  }, [live, pathname]);

  if (figures === null) return null;
  return (
    <p
      data-balance-pill=""
      className="num border-line-strong bg-raised text-fg-2 whitespace-nowrap rounded-full border px-3.5 py-[7px] text-[13px]"
    >
      Free <MoneyText paise={figures.freePaise} whole className="text-fg font-semibold" /> of{' '}
      <MoneyText paise={figures.totalPaise} whole />
    </p>
  );
}
