import Link from 'next/link';
import type { ReactNode } from 'react';

import { KisaFace, MoneyText, Pill } from '@fortitude/ui';

import type { ClosedTrade } from '../lib/api/decode/closed';
import type { AccountView, OrderRow, PositionRow, PositionsRisk } from '../lib/api/decode/trade';
import { istWhen } from '../lib/ist-format';
import { usdPrice } from '../lib/usd';
import { orderStatement, plainName } from '../lib/order-words';
import type { RupeePrices } from '../lib/server/position-prices';

import { ClosedTrades } from './closed-trades';
import { CancelEntryButton, PositionActions } from './position-actions';
import { AskKisaButton, NearStopNudge, OpenedAgo, PartlyFilledNudge } from './position-nudges';

/**
 * S25 from the server, drawn as the design's "journey" (docs/design/kisa/
 * positions.html): each trade is a line from its stop to its target, with
 * where it went in and where it is now.
 *
 * Every figure is read from `GET /v1/positions`, `GET /v1/orders` and
 * `GET /v1/account` for this render: nothing is kept from an earlier action
 * or assumed from a request. The rupees at the stop are the server's own
 * (`loss_at_stop_paise`: positive is a loss, negative a stop past the entry
 * that locks in a gain; `distance_to_stop_paise`: how far it can still move
 * against him), and so is "If every stop hit" (`at_risk_if_all_stops_hit_paise`).
 * Nothing here adds money up. Contracts, leverage and dollar prices sit behind
 * the Details line (rule 1). The journey line is labelled in rupees a unit
 * (`rupees`, at the api's own rate: `lib/server/position-prices.ts`); a trade
 * whose instrument has no rate is drawn without price labels, never guessed.
 *
 * Close, Move stop and Cancel entry call the server and show only what it
 * answered (`position-actions.tsx`). An old price greys the figures and never
 * takes the Close button away (rule 11). No slide anywhere: S25 is reachable
 * from a push (rule 15).
 *
 * "Could make" is the api's own figure (`gain_at_target_paise`); until it sends
 * one the target end shows its price only.
 */

/** Rule 11's age: a price older than this is not drawn as live. */
const STALE_SECONDS = 30;

/** An entry in one of these is still waiting to fill, so it can be cancelled. */
const WAITING = new Set(['approved', 'sent', 'partly_filled']);

/**
 * How far along the line, from the stop, counts as "close to the stop".
 * Assumption: a quarter of the way, as the design draws it. A picture
 * threshold, not a risk rule; it changes a colour and a note and blocks nothing.
 */
const NEAR_STOP = 0.25;

const GLYPHS: Record<string, string> = { gold: 'Au', silver: 'Ag', oil: 'Oil' };

/** The design's asset tile colours (`.asset.gold` …). */
const TILES: Record<string, string> = {
  gold: 'bg-[#fbf0d4] text-[#8a6410]',
  silver: 'bg-[#eceef2] text-[#4d5260]',
  oil: 'bg-[#e9e5f5] text-[#4b3f86]',
};

function firstWord(name: string): string {
  return name.toLowerCase().split(' ')[0] ?? '';
}

function glyph(name: string): string {
  const known = GLYPHS[firstWord(name)];
  if (known) return known;
  return name.replace(/[^A-Za-z0-9]/g, '').slice(0, 3) || '·';
}

/**
 * Where a price sits between the stop (0) and the target (1).
 *
 * Floats here are for drawing only: the result is a CSS percentage, never a
 * figure he reads or a number that reaches money code.
 */
function along(price: string, stop: string, target: string): number | null {
  const p = Number(price);
  const s = Number(stop);
  const t = Number(target);
  if (![p, s, t].every(Number.isFinite) || s === t) return null;
  return Math.min(1, Math.max(0, (p - s) / (t - s)));
}

/**
 * Under half a rupee reads as ₹0 once the paise are dropped, and ₹0 has no sign
 * and no colour (never "-₹0"). Integer paise as a string, compared as a bigint.
 */
function flat(paise: string): boolean {
  return /^-?\d+$/.test(paise) && BigInt(paise) > -50n && BigInt(paise) < 50n;
}

/** A paise string's sign, read off the string: it is never parsed into a float. */
const negative = (paise: string) => paise.startsWith('-');
const abs = (paise: string) => (negative(paise) ? paise.slice(1) : paise);

/**
 * What the stop does, in rupees, from `loss_at_stop_paise`: a loss ("−₹500"),
 * or a gain it locks in ("+₹120 kept"). Null when the server had no figure.
 */
function stopRupees(lossAtStop: string | null): { node: ReactNode; isLoss: boolean } | null {
  if (lossAtStop === null) return null;
  if (!negative(lossAtStop) && lossAtStop !== '0') {
    return {
      isLoss: true,
      node: (
        <MoneyText
          paise={`-${lossAtStop}`}
          whole
          signed
          tone="down"
          className="whitespace-nowrap"
        />
      ),
    };
  }
  return {
    isLoss: false,
    node: (
      <>
        <MoneyText paise={abs(lossAtStop)} whole signed tone="up" /> kept
      </>
    ),
  };
}

function Shield() {
  return (
    <svg width="12" height="12" viewBox="0 0 24 24" aria-hidden="true">
      <path d="M12 2l8 3v6c0 5-3.4 9.4-8 11-4.6-1.6-8-6-8-11V5z" fill="currentColor" />
    </svg>
  );
}

function Journey({
  name,
  entry,
  now,
  near,
  gain,
  stopEnd,
  stopPrice,
  targetPrice,
  targetEnd,
  entryPrice,
  nowPrice,
}: {
  name: string;
  entry: number;
  now: number | null;
  near: boolean;
  /** Whether the trade is up right now, from the server's unrealised figure. */
  gain: boolean;
  /** What the stop costs, rendered: "−₹500". */
  stopEnd: ReactNode;
  /** The prices a unit, in integer paise as the api's rate gives them. Null: no label. */
  stopPrice: string | null;
  targetPrice: string | null;
  /** What the target would make, rendered, when the api sent it. */
  targetEnd: ReactNode;
  entryPrice: string | null;
  nowPrice: string | null;
}) {
  const pct = (x: number) => `${(x * 100).toFixed(1)}%`;
  const runFrom = now === null ? entry : Math.min(entry, now);
  const runTo = now === null ? entry : Math.max(entry, now);
  // Keep the "Now" tag inside the card at either end of the line.
  const tagShift = now === null ? '-50%' : now > 0.8 ? '-86%' : now < 0.2 ? '-14%' : '-50%';
  return (
    <div data-part="journey">
      <div
        role="img"
        aria-label={
          near ? `${name} is close to its stop` : `${name} sits between its stop and its target`
        }
        className="relative mx-2 mt-14 h-2.5"
      >
        <div className="absolute inset-0 rounded-full bg-[linear-gradient(90deg,var(--color-risk),#f6c3b9_14%,var(--color-paper-2)_38%,var(--color-paper-2)_62%,#bfe8d1_86%,var(--color-gain))]" />
        {now === null ? null : (
          <div
            className={`absolute top-[3px] h-1 rounded-full opacity-75 transition-all duration-500 ${gain ? 'bg-gain' : 'bg-risk'}`}
            style={{ left: pct(runFrom), width: pct(runTo - runFrom) }}
          />
        )}
        <div
          className="bg-fg-3 absolute -top-[5px] h-5 w-0.5 -translate-x-1/2 rounded-sm"
          style={{ left: pct(entry) }}
        >
          <span className="text-fg-3 absolute left-1/2 top-6 -translate-x-1/2 whitespace-nowrap text-[11.5px]">
            In
            {entryPrice === null ? null : (
              <>
                {' '}
                <MoneyText paise={entryPrice} whole />
              </>
            )}
          </span>
        </div>
        {now === null ? null : (
          <div
            data-part="now"
            className={`absolute top-1/2 size-[22px] -translate-x-1/2 -translate-y-1/2 rounded-full border-[3px] bg-white shadow-[0_2px_8px_rgba(21,22,26,0.2)] transition-[left] duration-500 ${
              near ? 'border-risk ring-[6px] ring-[rgba(229,83,61,0.14)]' : 'border-fg'
            }`}
            style={{ left: pct(now) }}
          >
            <span
              className="bg-fg absolute bottom-[26px] left-1/2 whitespace-nowrap rounded-full px-2.5 py-1 text-xs font-semibold text-white"
              style={{ transform: `translateX(${tagShift})` }}
            >
              Now
              {nowPrice === null ? null : (
                <>
                  {' '}
                  <MoneyText paise={nowPrice} whole />
                </>
              )}
            </span>
          </div>
        )}
      </div>
      <div className="mt-9 flex justify-between gap-2.5 text-[12.5px]">
        <div data-part="stop-end" className="text-down">
          <b className="block text-[13px]">
            Stop
            {stopPrice === null ? null : (
              <>
                {' '}
                <MoneyText paise={stopPrice} whole />
              </>
            )}
          </b>
          {stopEnd}
        </div>
        <div data-part="target-end" className="text-up text-right">
          <b className="block text-[13px]">
            Target
            {targetPrice === null ? null : (
              <>
                {' '}
                <MoneyText paise={targetPrice} whole />
              </>
            )}
          </b>
          {targetEnd}
        </div>
      </div>
    </div>
  );
}

function PositionCardLive({
  p,
  waitingEntry,
  rupees,
}: {
  p: PositionRow;
  waitingEntry: OrderRow | undefined;
  rupees: RupeePrices | undefined;
}) {
  const name = plainName(p.displayName);
  const cardId = `pos-${p.symbol}`;
  const stale = p.markAgeSeconds === null || p.markAgeSeconds > STALE_SECONDS;
  const up = p.side === 'buy';
  const direction = up ? 'up' : 'down';
  const entry =
    p.stopPrice !== null && p.targetPrice !== null
      ? along(p.averageEntry, p.stopPrice, p.targetPrice)
      : null;
  const at =
    p.mark !== null && p.stopPrice !== null && p.targetPrice !== null
      ? along(p.mark, p.stopPrice, p.targetPrice)
      : null;
  const throughStop = p.distanceToStopPaise !== null && negative(p.distanceToStopPaise);
  const near = p.protected && ((at !== null && at <= NEAR_STOP) || throughStop);
  const stop = stopRupees(p.lossAtStopPaise);
  const gainAtTarget =
    p.gainAtTargetPaise != null && !negative(p.gainAtTargetPaise) && p.gainAtTargetPaise !== '0'
      ? p.gainAtTargetPaise
      : null;
  const tile = TILES[firstWord(p.displayName)] ?? 'bg-paper-2 text-fg-2';
  const rows: [string, string][] = [
    ['Contracts', String(p.contracts)],
    ['Leverage', p.leverage === null ? 'Not known' : `${p.leverage}x`],
    ['Margin', p.marginMode === 'cross' ? 'Cross' : 'Isolated'],
    ['Average entry', `$${usdPrice(p.averageEntry)}`],
    ['Latest mark price', p.mark === null ? 'Not known' : `$${usdPrice(p.mark)}`],
    ['Stop', p.stopPrice === null ? 'None' : `$${usdPrice(p.stopPrice)}`],
    ['Target', p.targetPrice === null ? 'None' : `$${usdPrice(p.targetPrice)}`],
    [
      'Forced close at',
      p.liquidationPrice === null ? 'Not known' : `$${usdPrice(p.liquidationPrice)}`,
    ],
  ];

  return (
    <article
      id={cardId}
      aria-label={`${name}, ${direction}`}
      className={`rounded-card bg-raised shadow-card scroll-mt-24 border px-4 pb-4 pt-[18px] sm:px-[22px] sm:pb-[18px] sm:pt-[22px] ${
        near ? 'border-risk/40' : 'border-line-strong'
      }`}
    >
      <header className="grid grid-cols-[40px_1fr_auto] items-center gap-3 sm:grid-cols-[44px_1fr_auto] sm:gap-3.5">
        <span
          aria-hidden="true"
          className={`font-display grid size-10 place-items-center rounded-xl text-sm font-bold sm:size-11 ${tile}`}
        >
          {glyph(p.displayName)}
        </span>
        <div className="min-w-0">
          <h3 className="font-display flex flex-wrap items-center gap-2 text-[19px] font-bold tracking-[-0.01em]">
            {name}, {direction}
            {waitingEntry ? (
              <Pill tone="warning">
                Partly filled ·{' '}
                <span className="num">
                  {waitingEntry.filledContracts} of {waitingEntry.sizeContracts}
                </span>
              </Pill>
            ) : null}
          </h3>
          <p className="text-fg-3 text-xs">
            Gains if {name} goes {up ? 'up' : 'down'}
          </p>
        </div>
        <div className={`text-right ${stale ? 'opacity-60' : ''}`}>
          <span className="text-fg-3 block text-xs font-semibold uppercase tracking-[0.06em]">
            Now
          </span>
          {p.unrealisedPaise === null ? (
            <span className="text-fg-3 text-sm">Not known</span>
          ) : (
            <MoneyText
              paise={flat(p.unrealisedPaise) ? '0' : p.unrealisedPaise}
              whole
              signed={!flat(p.unrealisedPaise)}
              size="lg"
              tone={
                flat(p.unrealisedPaise) ? 'default' : negative(p.unrealisedPaise) ? 'down' : 'up'
              }
              className="block !text-[28px] sm:!text-[36px]"
            />
          )}
        </div>
      </header>

      {stale ? (
        <p className="text-fg-3 mt-3 text-xs">
          The price is more than {STALE_SECONDS} seconds old, so the figures here may be out of
          date. Closing still works.
        </p>
      ) : null}

      {!p.protected ? (
        <p
          role="status"
          className="rounded-section border-risk/30 bg-risk-band text-down mt-4 border px-3.5 py-2.5 text-[13px] font-medium"
        >
          This trade has lost its stop. Set one below, or close it.
        </p>
      ) : null}

      {waitingEntry ? (
        <PartlyFilledNudge
          orderId={waitingEntry.orderId}
          filled={waitingEntry.filledContracts}
          ordered={waitingEntry.sizeContracts}
        />
      ) : null}

      {entry !== null ? (
        <div className={stale ? 'opacity-60' : ''}>
          <Journey
            name={name}
            entry={entry}
            now={at}
            near={near}
            gain={p.unrealisedPaise !== null && !negative(p.unrealisedPaise)}
            stopEnd={stop?.node ?? null}
            stopPrice={rupees?.stop ?? null}
            targetPrice={rupees?.target ?? null}
            targetEnd={
              gainAtTarget === null ? null : (
                <MoneyText paise={gainAtTarget} whole signed tone="up" />
              )
            }
            entryPrice={rupees?.entry ?? null}
            nowPrice={rupees?.mark ?? null}
          />
        </div>
      ) : p.protected && p.targetPrice === null ? (
        <p className="text-fg-2 mt-4 text-[13px]">
          No target is set, so it stays open until the stop fills or you close it.
        </p>
      ) : null}

      {near ? (
        <NearStopNudge
          cardId={cardId}
          name={name}
          distance={
            p.distanceToStopPaise === null || throughStop ? null : (
              <MoneyText paise={p.distanceToStopPaise} whole />
            )
          }
          loss={
            stop?.isLoss && p.lossAtStopPaise !== null ? (
              <MoneyText paise={p.lossAtStopPaise} whole />
            ) : null
          }
        />
      ) : null}

      <div className="border-line text-fg-2 mt-4 flex flex-wrap items-center gap-x-4 gap-y-2 border-t pt-3.5 text-sm">
        {stop === null ? null : (
          <span data-part="risk">
            {stop.isLoss ? (
              <>
                Can lose{' '}
                <b className="text-down font-semibold">
                  <MoneyText paise={p.lossAtStopPaise ?? '0'} whole />
                </b>
              </>
            ) : (
              <>
                Can&apos;t lose: stop keeps <b className="font-semibold">{stop.node}</b>
              </>
            )}
          </span>
        )}
        {gainAtTarget === null ? null : (
          <span data-part="reward">
            Could make{' '}
            <b className="text-up font-semibold">
              <MoneyText paise={gainAtTarget} whole />
            </b>
          </span>
        )}
        {p.protected ? (
          <span className="bg-protected-bg text-up inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-semibold">
            <Shield />
            Protected
          </span>
        ) : (
          <Pill tone="danger">Stop missing</Pill>
        )}
        {flat(p.realisedPaise) ? null : (
          <span>
            Already booked{' '}
            <MoneyText
              paise={p.realisedPaise}
              whole
              signed
              tone={negative(p.realisedPaise) ? 'down' : 'up'}
              className="font-semibold"
            />
          </span>
        )}
        <OpenedAgo at={p.openedAt} className="text-fg-3 text-xs sm:ml-auto" />
      </div>

      <details className="mt-1">
        <summary className="text-link hover:text-link-hover min-h-11 cursor-pointer text-sm font-medium leading-[44px]">
          Details: contracts, leverage, $ prices, margin
        </summary>
        <dl className="rounded-section bg-high px-3 py-2 text-[13px]">
          {rows.map(([k, v]) => (
            <div key={k} className="flex justify-between gap-3 py-1">
              <dt className="text-fg-3">{k}</dt>
              <dd className="num m-0">{v}</dd>
            </div>
          ))}
          <div className="flex justify-between gap-3 py-1">
            <dt className="text-fg-3">Margin held</dt>
            <dd className="num m-0">
              {p.marginPaise === null ? 'Not known' : <MoneyText paise={p.marginPaise} whole />}
            </dd>
          </div>
        </dl>
      </details>
      <PositionActions
        symbol={p.symbol}
        displayName={name}
        direction={direction}
        stopPrice={p.stopPrice}
        stopRupeePaise={rupees?.stop ?? null}
        lossAtStopPaise={p.lossAtStopPaise}
        lossAtStop={stop?.node ?? null}
        extra={<AskKisaButton cardId={cardId} name={name} />}
      />
    </article>
  );
}

function Tile({
  label,
  note,
  children,
  part,
}: {
  label: string;
  note: string;
  children: ReactNode;
  part?: string;
}) {
  return (
    <div
      data-part={part}
      className="rounded-kisa border-line-strong bg-raised shadow-card flex items-center justify-between gap-3 border px-4 py-3 sm:block sm:px-[18px] sm:py-4"
    >
      <span className="text-fg-3 text-xs font-semibold uppercase tracking-[0.06em]">{label}</span>
      <div className="font-display text-2xl font-bold leading-[1.1] sm:mt-1 sm:text-[30px]">
        {children}
      </div>
      <p className="text-fg-3 mt-0.5 hidden text-xs sm:block">{note}</p>
    </div>
  );
}

/** The api's reason for a state, only when it is already a sentence: a code is never shown. */
function readableReason(reason: string | null): string | null {
  if (reason === null) return null;
  return /^[A-Z][^_]*\s[^_]*$/.test(reason.trim()) ? reason.trim() : null;
}

export function LivePositions({
  positions,
  orders,
  risk = null,
  account = null,
  aside,
  rupees = {},
  closed = null,
}: {
  positions: PositionRow[];
  orders: OrderRow[];
  /** Rupee prices a unit for each open trade, from the api's rate (`position-prices.ts`). */
  rupees?: Record<string, RupeePrices>;
  /** The server's "if every stop hit" total. Null when that read failed. */
  risk?: PositionsRisk | null;
  /** The wallet's own figures. Null when that read failed: its tile is left out. */
  account?: AccountView | null;
  /** His closed trades from `GET /v1/trades/closed`, newest first. Null when that read failed. */
  closed?: readonly ClosedTrade[] | null;
  /** The side column (the brake): beside the trades when wide, under them on a phone. */
  aside?: ReactNode;
}) {
  const waiting = orders.filter((o) => o.role === 'entry' && WAITING.has(o.state));
  const partly = new Map(
    waiting.filter((o) => o.state === 'partly_filled').map((o) => [o.symbol, o] as const),
  );
  const unprotected = positions.filter((p) => !p.protected).length;
  const atRisk = risk?.atRiskIfAllStopsHitPaise ?? null;

  return (
    <>
      <section aria-label="Summary" className="mb-6 grid grid-cols-1 gap-2 sm:grid-cols-3 sm:gap-3">
        <Tile
          label="Open trades"
          note={
            positions.length === 0
              ? 'Nothing open right now'
              : unprotected === 0
                ? 'Each one protected by a stop'
                : `${unprotected} without a stop`
          }
        >
          <span className="num">{positions.length}</span>
        </Tile>
        {risk === null ? null : (
          <Tile
            part="all-stops"
            label="If every stop hit"
            note="The most you can lose, all together"
          >
            {atRisk === null ? (
              <span className="text-fg-3 text-base font-semibold">Not known</span>
            ) : atRisk === '0' ? (
              <MoneyText paise="0" whole />
            ) : (
              <MoneyText paise={`-${atRisk}`} whole signed tone="down" />
            )}
          </Tile>
        )}
        {account === null ? null : (
          <Tile label="Right now" note="Open trades at live prices, before closing fees">
            <MoneyText
              paise={flat(account.unrealisedPaise) ? '0' : account.unrealisedPaise}
              whole
              signed={!flat(account.unrealisedPaise)}
              tone={
                flat(account.unrealisedPaise)
                  ? 'default'
                  : negative(account.unrealisedPaise)
                    ? 'down'
                    : 'up'
              }
            />
          </Tile>
        )}
      </section>

      <ClosedTrades part="receipt" trades={closed} />

      <div className="grid items-start gap-[22px] lg:grid-cols-[minmax(0,1.55fr)_minmax(0,1fr)]">
        <div className="min-w-0">
          <h2 className="sr-only">Open trades</h2>
          {positions.length === 0 ? (
            <div className="rounded-card border-line-strong bg-raised text-fg-2 flex items-center gap-3 border px-5 py-5 text-sm">
              <KisaFace size={32} className="shrink-0" />
              <p>
                Nothing is open. Build a trade from a{' '}
                <Link href="/trade/chart/gold" className="text-link hover:text-link-hover">
                  chart
                </Link>{' '}
                or the{' '}
                <Link href="/trade/ticket" className="text-link hover:text-link-hover">
                  ticket
                </Link>
                .
              </p>
            </div>
          ) : (
            <div aria-label="Open trades" role="list" className="flex flex-col gap-4">
              {positions.map((p) => (
                <div role="listitem" key={`${p.symbol}-${p.openedAt}`}>
                  <PositionCardLive
                    p={p}
                    waitingEntry={partly.get(p.symbol)}
                    rupees={rupees[p.symbol]}
                  />
                </div>
              ))}
            </div>
          )}

          <ClosedTrades part="history" trades={closed} />

          {waiting.length === 0 ? null : (
            <>
              <h2 className="text-fg-3 mb-2 mt-8 text-xs font-semibold uppercase tracking-[0.06em]">
                Waiting to fill
              </h2>
              <ul className="divide-line rounded-card border-line-strong bg-raised divide-y border">
                {waiting.map((o) => (
                  <li
                    key={o.orderId}
                    className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 px-4 py-3"
                  >
                    <span className="text-sm">
                      <b className="font-semibold">{plainName(o.displayName)}</b>,{' '}
                      {o.side === 'buy' ? 'up' : 'down'}
                      <span className="text-fg-3 block text-[13px]">
                        {orderStatement(o)}
                        {readableReason(o.stateReason) === null
                          ? ''
                          : ` · ${readableReason(o.stateReason)}`}
                      </span>
                    </span>
                    <CancelEntryButton orderId={o.orderId} />
                  </li>
                ))}
              </ul>
            </>
          )}

          <h2 className="text-fg-3 mb-2 mt-8 text-xs font-semibold uppercase tracking-[0.06em]">
            Recent orders
          </h2>
          {orders.length === 0 ? (
            <p className="text-fg-2 text-sm">No orders yet.</p>
          ) : (
            <ul className="divide-line rounded-card border-line-strong bg-raised divide-y border">
              {orders.map((o) => (
                <li key={o.orderId} className="flex items-center justify-between gap-x-4 px-4 py-2">
                  <span className="min-w-0 text-sm">
                    <b className="font-semibold">{plainName(o.displayName)}</b>: {orderStatement(o)}
                    <span className="text-fg-3 block text-[13px]">
                      {istWhen(o.createdAt)}
                      {readableReason(o.stateReason) === null
                        ? ''
                        : ` · ${readableReason(o.stateReason)}`}
                    </span>
                  </span>
                  <Link
                    href={`/orders/${encodeURIComponent(o.orderId)}/why`}
                    prefetch={false}
                    className="text-link hover:text-link-hover inline-flex min-h-11 shrink-0 items-center whitespace-nowrap text-[13px] font-semibold"
                  >
                    Why →
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </div>
        {aside === undefined ? null : (
          <aside aria-label="The brake" className="min-w-0 lg:sticky lg:top-[84px]">
            {aside}
          </aside>
        )}
      </div>
    </>
  );
}
