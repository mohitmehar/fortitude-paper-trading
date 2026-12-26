import { unstable_rethrow } from 'next/navigation';
import Link from 'next/link';

import { MoneyText, cn } from '@fortitude/ui';

import { ContinueSetup, apiStateMessage, setupUnfinished } from '@/components/api-state';
import { BADGE_PLAIN, BTN_GHOST, CARD_LIFT, LABEL } from '@/components/onboarding/styles';
import { nearStop, type StopFigures } from '@/lib/api/decode/home';
import {
  getHomeAccount,
  getHomePositions,
  type HomeAccount,
  type HomePositions,
} from '@/lib/api/home';
import type { PositionRow } from '@/lib/api/decode/trade';
import { getClosedTrades } from '@/lib/api/server';

import { AssetMark } from './asset-mark';

/**
 * "Your practice money": the paper wallet's own figures (`GET /v1/account`,
 * closed trades, fees and funding included), what is open now, and "If every
 * stop hit" - the engine's own `at_risk_if_all_stops_hit_paise` from
 * `GET /v1/positions`, never a sum made here.
 *
 * Each open row shows what its stop would lose (`loss_at_stop_paise`) and,
 * when the price is close, how far it is from the stop
 * (`distance_to_stop_paise`). A figure this card cannot read is not drawn.
 *
 * "+Rs X today" is the api's realised result for the trading day
 * (`GET /v1/trades/closed`'s `today`, every close netted by its one result
 * formula), with how many trades it covers. Open trades are not in it: what
 * they are worth now is on each row.
 */

const SHOWN = 3;

export function MoneyCardFrame({ children }: { children: React.ReactNode }) {
  return (
    <section id="money" aria-label="Your practice money" className={cn(CARD_LIFT, 'min-w-0')}>
      <div className="flex items-center justify-between gap-3">
        <h2 className={LABEL}>Your practice money</h2>
        <span className={BADGE_PLAIN}>Not real money</span>
      </div>
      {children}
    </section>
  );
}

/** A share of the account, as a bar width. Integer maths; no figure is read off it. */
function share(part: number, whole: number): number {
  if (whole <= 0 || part <= 0) return 0;
  return Math.min(100, Math.round((part * 100) / whole));
}

export async function MoneyCard() {
  let account: HomeAccount;
  try {
    account = await getHomeAccount();
  } catch (error) {
    unstable_rethrow(error);
    const { title, detail } = apiStateMessage(error);
    return (
      <MoneyCardFrame>
        <p className="mt-4 font-semibold">{title}</p>
        <p className="text-fg-2 mt-1 text-sm">{detail}</p>
        {setupUnfinished(error) ? <ContinueSetup /> : null}
      </MoneyCardFrame>
    );
  }
  let held: HomePositions | null = null;
  try {
    held = await getHomePositions();
  } catch (error) {
    unstable_rethrow(error);
    held = null;
  }
  // Today's realised result: the api's own sum of the trades closed since the
  // trading day began (00:00 UTC, 05:30 IST). Not drawn when that read fails.
  const today = await getClosedTrades(1).then(
    (c) => c.today,
    (error: unknown) => {
      unstable_rethrow(error);
      return null;
    },
  );
  const positions = held?.rows ?? null;
  const atRisk = held?.stops?.atRiskPaise ?? null;

  const inTrades = share(account.lockedPaise, account.equityPaise);
  const risked = share(atRisk ?? 0, account.equityPaise);

  return (
    <MoneyCardFrame>
      <div className="mt-3">
        <MoneyText paise={account.equityPaise} whole size="xl" />
      </div>
      {today !== null && today.trades > 0 ? (
        <p
          data-part="today-result"
          className={cn(
            'mt-1.5 text-sm font-semibold',
            Math.abs(today.resultPaise) < 50
              ? 'text-fg-2'
              : today.resultPaise < 0
                ? 'text-down'
                : 'text-up',
          )}
        >
          {Math.abs(today.resultPaise) < 50 ? (
            <>₹0 today</>
          ) : (
            <>
              <MoneyText paise={today.resultPaise} whole signed /> today
            </>
          )}
          <span className="text-fg-3 font-normal">
            {' '}
            · {today.trades === 1 ? '1 trade closed' : `${today.trades} trades closed`}
          </span>
        </p>
      ) : null}
      {today !== null && today.trades === 0 ? (
        // Honest when there is nothing today: no made-up zero, no "started with".
        <p data-part="today-result" className="text-fg-2 mt-1.5 text-sm">
          No trades closed today
        </p>
      ) : null}
      <div
        className="bg-paper-2 mt-4 flex h-2.5 overflow-hidden rounded-full"
        role="img"
        aria-label={
          atRisk === null
            ? `${inTrades}% held by open trades`
            : `${inTrades}% held by open trades, ${risked}% would go if every stop hit`
        }
      >
        <i className="bg-fg block h-full" style={{ width: `${inTrades}%` }} />
        <i className="bg-kisa block h-full" style={{ width: `${risked}%` }} />
      </div>
      <dl className={cn('mt-[18px] grid', atRisk === null ? 'grid-cols-2' : 'grid-cols-3')}>
        <div className="py-1">
          <dt className={LABEL}>In trades</dt>
          <dd>
            <MoneyText paise={account.lockedPaise} whole size="md" />
          </dd>
        </div>
        <div className="border-line border-l py-1 pl-[18px]">
          <dt className={LABEL}>Free</dt>
          <dd>
            <MoneyText paise={account.freePaise} whole size="md" />
          </dd>
        </div>
        {atRisk === null ? null : (
          <div className="border-line border-l py-1 pl-[18px]">
            <dt className={LABEL}>If every stop hit</dt>
            <dd>
              <MoneyText
                paise={-atRisk}
                whole
                round="up"
                size="md"
                tone={atRisk > 0 ? 'down' : 'default'}
              />
            </dd>
          </div>
        )}
      </dl>

      <div className="border-line my-4 border-t" />

      {positions === null ? (
        <p className="text-fg-2 text-sm">Your open trades could not be read just now.</p>
      ) : positions.length === 0 ? (
        <p className="text-fg-2 text-sm">
          Nothing open. Your first trade is a draft you check; only your slide places it.
        </p>
      ) : (
        <ul aria-label="Open trades" className="flex flex-col">
          {positions.slice(0, SHOWN).map((p) => (
            <OpenRow key={p.symbol} position={p} stop={held?.stops?.bySymbol[p.symbol] ?? null} />
          ))}
        </ul>
      )}

      <Link
        href={positions && positions.length > 0 ? '/positions' : '/trade/ticket'}
        className={cn(BTN_GHOST, 'mt-4 w-full')}
      >
        {positions && positions.length > 0
          ? positions.length > SHOWN
            ? `See all ${positions.length} trades`
            : 'See all trades'
          : 'Place a paper trade'}
      </Link>
    </MoneyCardFrame>
  );
}

function OpenRow({ position: p, stop }: { position: PositionRow; stop: StopFigures | null }) {
  const way = p.side === 'buy' ? 'up' : 'down';
  const result = p.unrealisedPaise === null ? null : BigInt(p.unrealisedPaise);
  const loss = stop?.lossAtStopPaise ?? null;
  const distance = stop?.distanceToStopPaise ?? null;
  const close = p.protected && nearStop(distance, loss);
  return (
    <li className="border-line grid grid-cols-[auto_1fr_auto] items-center gap-3 border-b py-2.5 last:border-b-0">
      <AssetMark symbol={p.symbol} />
      <div className="min-w-0">
        <b className="block truncate">
          {p.displayName}, {way}
        </b>
        {!p.protected ? (
          <span className="text-down text-xs font-semibold">No stop on this one</span>
        ) : close && distance !== null ? (
          <span className="text-down text-xs font-semibold">
            {distance <= 0 ? (
              'At your stop'
            ) : (
              <>
                <MoneyText paise={distance} whole round="down" /> more against you hits your stop
              </>
            )}
          </span>
        ) : (
          <span className="text-up text-xs font-semibold">● Protected by your stop</span>
        )}
      </div>
      <div className="text-right">
        {result === null ? (
          <span className="text-fg-3 text-xs">No fresh price</span>
        ) : (
          <MoneyText
            paise={result}
            whole
            signed
            size="md"
            tone={result > 0n ? 'up' : result < 0n ? 'down' : 'default'}
          />
        )}
        {loss === null ? null : (
          <div className="text-fg-3 text-xs">
            {loss > 0 ? (
              <>
                can lose <MoneyText paise={loss} whole round="up" /> on this trade
              </>
            ) : (
              <>
                stop keeps <MoneyText paise={-loss} whole round="down" />
              </>
            )}
          </div>
        )}
      </div>
    </li>
  );
}
