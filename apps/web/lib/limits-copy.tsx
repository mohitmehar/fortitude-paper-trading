import type { ReactNode } from 'react';

import { MoneyText } from '@fortitude/ui';

/**
 * K3: the eight risk checks in plain words, for the limits screen.
 *
 * The figures that are his come from his signed limits (`/v1/limits`). The
 * four that are the engine's own are **copies** of its constants, kept here
 * with where they live, because the api does not serve them yet:
 *
 * - 30 seconds: `fortitude_engine.risk.checks.PRICE_BLOCK_SECONDS` (rule 11)
 * - 3 stop distances: `LIQ_STOP_MULTIPLE`
 * - a fifth of the account spare: `FREE_MARGIN_FRACTION_BPS` (2000)
 * - 0.5% of the live price: `ENTRY_BAND`
 *
 * The engine still decides every order, so a stale copy here would make a
 * sentence wrong, never a trade.
 */
export const PRICE_BLOCK_SECONDS = 30;
export const LIQ_STOP_MULTIPLE = 3;
export const ENTRY_BAND_PCT = '0.5%';

export interface CheckFigures {
  perTrade?: string;
  day?: string;
  total?: string;
  leverage: number | null;
  open: number | null;
  trades: number | null;
}

export function CHECKS(f: CheckFigures): ReactNode[] {
  const money = (p?: string) => (p === undefined ? 'your limit' : <MoneyText paise={p} whole />);
  return [
    <>
      <b>The market is open and prices are fresh</b>, under {PRICE_BLOCK_SECONDS} seconds old.
      It&rsquo;s in your limits, nobody else owns it, and it isn&rsquo;t resting after a stop.
    </>,
    <>
      <b>The loss at your stop fits one trade.</b> Size comes from your stop, so a stop hit costs no
      more than {money(f.perTrade)}, fees included.
    </>,
    <>
      <b>Leverage is at or under your {f.leverage ?? 5}x cap</b>, and the forced close sits at least{' '}
      {LIQ_STOP_MULTIPLE} times further away than your stop.
    </>,
    <>
      <b>There&rsquo;s enough free money</b>, with a fifth of your account still spare afterwards.
    </>,
    <>
      <b>The price is close to the live price</b>, within {ENTRY_BAND_PCT}, for orders that fill
      straight away.
    </>,
    <>
      <b>It isn&rsquo;t a repeat.</b> The same signal can&rsquo;t send two orders.
    </>,
    <>
      <b>Today&rsquo;s losses plus this trade&rsquo;s risk fit</b> your {money(f.day)} day and{' '}
      {money(f.total)} total, and you haven&rsquo;t hit your stop-outs for the day.
    </>,
    <>
      <b>Open trades and today&rsquo;s count have room</b>
      {f.open !== null && f.trades !== null
        ? `: ${f.open} open at once, ${f.trades} new a day.`
        : '.'}
    </>,
  ];
}
