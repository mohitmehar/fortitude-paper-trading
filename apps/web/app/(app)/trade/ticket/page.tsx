import { unstable_rethrow } from 'next/navigation';

import { ShowMeAround } from '@/components/kisa';
import { TicketForm } from '@/components/ticket-form';
import { getHomeInstruments } from '@/lib/api/home';
import { getLimits, getPositions } from '@/lib/api/server';
import { API_SYMBOL } from '@/lib/api/symbols';
import { findInstrument, INSTRUMENTS } from '@/lib/instruments';
import { perTradeLimitPaise } from '@/lib/risk-default';
import { pickTicketDefault } from '@/lib/ticket-default';

export const metadata = { title: 'Simple trade · Fortitude' };

/** Read on every visit: the ticket opens on what is open now and what he does not hold. */
export const instant = false;

/**
 * S14, the simple ticket: Option A of `docs/design/kisa/trade-options.html`, on
 * the Kisa paper look (`trade.html`).
 *
 * It opens on the first market that is open right now and has no open trade of
 * his (`pickTicketDefault`), so the starting trade is one he can place. If no
 * market qualifies it still opens, and says plainly why. When his positions or
 * the markets cannot be read it says nothing it does not know.
 */
export default async function TicketPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const asked = (await searchParams).instrument;
  const named = typeof asked === 'string' ? findInstrument(asked)?.id : undefined;
  let held = new Set<string>();
  let open: Map<string, boolean> | null = null;
  try {
    held = new Set((await getPositions()).map((p) => p.symbol));
  } catch (error) {
    unstable_rethrow(error);
  }
  try {
    open = new Map((await getHomeInstruments()).map((r) => [r.symbol, r.marketOpen]));
  } catch (error) {
    unstable_rethrow(error);
  }
  let limit: bigint | null = null;
  try {
    limit = perTradeLimitPaise((await getLimits()).accountLimits);
  } catch (error) {
    unstable_rethrow(error);
  }
  const openTrades = INSTRUMENTS.filter((i) => held.has(API_SYMBOL[i.id])).map((i) => i.id);
  const pick = pickTicketDefault(open, held);
  return (
    <>
      <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className="text-fg-3 text-xs font-semibold uppercase tracking-[0.08em]">
            Trade · three ways
          </p>
          <h1 className="text-[28px] font-bold leading-[1.1] sm:text-[34px]">Simple trade</h1>
          <p className="text-fg-2 mt-1.5 text-[15px]">
            Each trade can lose at most your per-trade limit. Choose leverage or capital, and see
            what you lose at the stop, make at the target, and how often each was reached.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <span className="text-fg-3 text-xs">In rupees · live prices · paper, not real money</span>
          <ShowMeAround />
        </div>
      </div>
      {pick.none ? (
        <p
          data-part="nothing-open"
          className="border-line-strong bg-raised text-fg-2 mb-4 rounded-2xl border px-4 py-3 text-sm"
        >
          {pick.why === 'all_held'
            ? 'Every open market already has a trade of yours. You can still add to one below.'
            : 'No market is open to trade right now. Look around below; a trade can only be placed once its market opens.'}
        </p>
      ) : null}
      <TicketForm
        defaultInstrument={named ?? pick.id}
        openInstruments={openTrades}
        perTradeLimitPaise={limit === null ? undefined : String(limit)}
      />
    </>
  );
}
