'use client';

import Link from 'next/link';
import { useId, useRef, useState, type ReactNode } from 'react';

import { Callout, MoneyText, Pill } from '@fortitude/ui';

import { AssetBadge } from '@/components/asset-badge';
import { ExplainTerm } from '@/components/explain-term';
import { KisaFace, useFirstVisitTour, type KisaTourStep } from '@/components/kisa';
import { WhereItCloses } from '@/components/trade-card-flow';
import { TradeActionBar, useInView } from '@/components/trade-action-bar';
import {
  SizedResult,
  SizingControls,
  StopAndTarget,
  useSizedTrade,
} from '@/components/trade/option-a';
import type { OrderType, Side } from '@/lib/contracts';
import { findInstrument, INSTRUMENTS } from '@/lib/instruments';
import { ticketReviewHref } from '@/lib/review-href';

/**
 * Simple trade (T2, T14) — S14, Option A of `docs/design/kisa/trade-options.html`
 * on the Kisa paper look.
 *
 * The stop he set at sign-up (his per-trade limit, in Limits) is used on every
 * trade and never typed here. He picks a market and a direction, then one
 * thing: leverage or capital, on one slider, with the other held at its
 * default. The engine places the stop where his stop amount is lost on
 * capital x leverage, the target 1.5x, 2x or 3x that distance away, sizes and
 * checks the card, and counts how often the last 90 days reached the stop and
 * the target (`components/trade/option-a.tsx`). Every figure on this screen is
 * the server's.
 *
 * "Review" hands every choice, leverage included, to the trade card
 * (`ticketReviewHref`), which builds it again, opens on the same leverage and
 * carries the slide. Isolated or cross is chosen on the card, as before.
 *
 * Talking a trade through is Chat trade (`/trade/chat`), one link away.
 *
 * **D3 overrides the spec's own table here.** The engine takes a set entry as
 * a limit and nothing more (no trigger, time in force or post-only/
 * reduce-only), so the order types are market and limit, and the rest are
 * named as not available yet rather than offered.
 */

const INPUT =
  'min-h-11 w-full rounded-control border border-line-faint bg-surface px-3 text-[15px] text-fg focus-visible:border-link';
const CHIP =
  'inline-flex min-h-11 cursor-pointer items-center justify-center gap-2 rounded-full border border-line-strong bg-surface px-3.5 text-[13px] font-medium text-fg-2 has-checked:border-fg has-checked:bg-fg has-checked:text-bg has-focus-visible:outline-2 has-focus-visible:outline-link';

const ORDER_TYPE_WORDS: Record<OrderType, string> = {
  market: 'Market',
  limit: 'Limit',
  stop_limit: 'Stop-limit',
};

const TICKET_TOUR: readonly KisaTourStep[] = [
  {
    el: '[data-kisa="ticket-form"]',
    text: 'Your per-trade limit is the most any trade can lose. Choose leverage or capital on the slider; the other stays put.',
  },
  {
    el: '[data-kisa="ticket-preview"]',
    text: 'What you lose at the stop and make at the target, and how often a stop that close was hit. All worked out by the engine.',
  },
  {
    el: '[data-kisa="ticket-review"]',
    text: 'Review opens the full card with your choices. Nothing is placed until you slide it, and only you can.',
    yes: 'Done',
  },
];

/** "Silver (tracks the SLV silver fund)" reads as "Silver" on a chip. */
const shortName = (plainName: string) => plainName.replace(/\s*\(.*\)$/, '');

function Field({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: ReactNode;
  children: (id: string) => ReactNode;
}) {
  const id = useId();
  return (
    <div className="flex flex-col gap-1.5">
      <label htmlFor={id} className="text-fg-2 text-[13px] font-medium">
        {label}
      </label>
      {children(id)}
      {hint ? <p className="text-fg-3 text-xs leading-snug">{hint}</p> : null}
    </div>
  );
}

/** A price in rupees a unit. The text goes to the server as typed. */
function RupeeInput({
  id,
  name,
  value,
  onChange,
}: {
  id: string;
  name: string;
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <div className="rounded-control border-line-faint bg-surface focus-within:border-link flex min-h-11 items-center gap-1.5 border px-3">
      <b className="text-fg-2" aria-hidden="true">
        ₹
      </b>
      <input
        id={id}
        name={name}
        inputMode="decimal"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="num w-full min-w-0 bg-transparent text-[15px] outline-none"
      />
    </div>
  );
}

/** A limit price he typed: a positive amount in rupees a unit. */
const PRICE_TEXT = /^\d+(\.\d{1,2})?$/;

export function TicketForm({
  defaultInstrument = 'gold',
  openInstruments = [],
  perTradeLimitPaise,
}: {
  defaultInstrument?: string;
  /** Instruments he already has an open trade in, so the page can say so. */
  openInstruments?: readonly string[];
  /** His per-trade limit in paise: the stop amount on every trade. */
  perTradeLimitPaise?: string;
}) {
  const [instrument, setInstrument] = useState(defaultInstrument);
  const [side, setSide] = useState<Side>('buy');
  const [orderType, setOrderType] = useState<OrderType>('market');
  const [limitText, setLimitText] = useState('');
  const [moreOpen, setMoreOpen] = useState(false);
  const reviewRef = useRef<HTMLAnchorElement>(null);
  const reviewInView = useInView(reviewRef);
  const moreId = useId();

  const spec = findInstrument(instrument);
  useFirstVisitTour('trade-ticket', TICKET_TOUR);

  const limitPrice = limitText.trim().replace(/,/g, '');
  const limitReady = orderType !== 'limit' || PRICE_TEXT.test(limitPrice);
  const trade = useSizedTrade({
    instrument,
    side,
    entryRupees: orderType === 'limit' && limitReady ? limitPrice : undefined,
    enabled: limitReady,
  });
  const { sized, pending } = trade;

  const reviewHref = ticketReviewHref({
    instrument,
    side,
    preview: sized?.preview ?? null,
    orderType,
    leverage: sized?.leverage ?? 1,
  });
  const canReview = limitReady && sized !== null && sized.preview.allowed && !pending;
  const openNote =
    spec !== undefined && openInstruments.includes(instrument)
      ? `You already have a ${shortName(spec.plainName).toLowerCase()} trade open. A new one adds to what you have at risk.`
      : null;
  const stopAmount = sized?.preview.requestedMaxLossPaise ?? perTradeLimitPaise;
  const name = spec === undefined ? 'The price' : shortName(spec.plainName);

  return (
    <div
      role="form"
      aria-label="Simple trade ticket"
      className="max-[47.5rem]:pb-24 grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,460px)]"
    >
      <div className="flex min-w-0 flex-col gap-3 lg:sticky lg:top-24">
        <section
          aria-label="Trade form"
          data-kisa="ticket-form"
          className="rounded-card border-line-strong bg-raised shadow-card flex flex-col gap-5 border p-5"
        >
          <fieldset className="flex flex-col gap-1.5">
            <legend className="text-fg-2 mb-1.5 text-[13px] font-medium">1 · Market</legend>
            <div className="flex flex-wrap gap-2">
              {INSTRUMENTS.map((i) => (
                <label key={i.id} className={CHIP} title={i.plainName}>
                  <input
                    type="radio"
                    name="instrument"
                    value={i.id}
                    checked={instrument === i.id}
                    onChange={() => setInstrument(i.id)}
                    className="sr-only"
                  />
                  {shortName(i.plainName)}
                </label>
              ))}
            </div>
            {spec?.trackingNote !== undefined ? (
              <p className="text-fg-3 text-xs">{spec.trackingNote}</p>
            ) : null}
          </fieldset>

          <fieldset className="flex flex-col gap-1.5">
            <legend className="text-fg-2 mb-1.5 text-[13px] font-medium">
              2 · Which way do you think it goes?
            </legend>
            <div className="grid grid-cols-2 gap-2">
              {(
                [
                  ['buy', 'Up', 'You make money if it rises'],
                  ['sell', 'Down', 'You make money if it falls'],
                ] as const
              ).map(([value, label, sub]) => (
                <label
                  key={value}
                  className="rounded-control border-line-strong bg-surface has-checked:border-fg has-checked:bg-fg has-checked:text-bg has-focus-visible:outline-link has-focus-visible:outline-2 flex min-h-12 cursor-pointer flex-col items-center justify-center border px-3 py-1.5 text-[15px] font-semibold"
                >
                  <input
                    type="radio"
                    name="direction"
                    value={value}
                    checked={side === value}
                    onChange={() => setSide(value)}
                    className="sr-only"
                  />
                  <span>{label}</span>
                  <small className="text-xs font-normal opacity-75">{sub}</small>
                </label>
              ))}
            </div>
          </fieldset>

          <div className="flex flex-col gap-1">
            <p className="text-fg-2 text-[13px] font-medium">3 · Most you can lose</p>
            <p className="text-[15px]">
              {stopAmount === undefined ? (
                'Most you can lose on a trade: your per-trade limit.'
              ) : (
                <>
                  <b className="num text-down">
                    <MoneyText paise={stopAmount} whole />
                  </b>{' '}
                  a trade at most: your per-trade limit.
                </>
              )}{' '}
              <Link
                href="/limits"
                className="text-link hover:text-link-hover inline-flex min-h-11 items-center text-[13px] font-medium"
              >
                Change in Limits
              </Link>
            </p>
            <p className="text-fg-3 text-xs leading-snug">
              A bigger position puts the stop closer to the price, and a closer stop is hit more
              often.
            </p>
          </div>

          <div className="flex flex-col gap-1.5">
            <p className="text-fg-2 text-[13px] font-medium">4 · How big</p>
            <SizingControls trade={trade} />
          </div>

          <div className="rounded-section border-line-strong border">
            <button
              type="button"
              aria-expanded={moreOpen}
              aria-controls={moreId}
              onClick={() => setMoreOpen((o) => !o)}
              className="flex min-h-11 w-full items-center gap-2 px-4 text-left text-sm font-medium"
            >
              More order types
              <span className="text-fg-3 ml-auto text-[13px] font-normal">
                {ORDER_TYPE_WORDS[orderType]}
              </span>
              <span aria-hidden="true">{moreOpen ? '▴' : '▾'}</span>
            </button>
            <div
              id={moreId}
              hidden={!moreOpen}
              className="border-line flex flex-col gap-4 border-t px-4 pb-4 pt-3"
            >
              <Field label="Order type">
                {(id) => (
                  <select
                    id={id}
                    name="order_type"
                    value={orderType}
                    onChange={(e) => setOrderType(e.target.value as OrderType)}
                    className={INPUT}
                  >
                    <option value="market">Market: fill now at the going price</option>
                    <option value="limit">Limit: wait for your price</option>
                  </select>
                )}
              </Field>
              {orderType === 'limit' ? (
                <Field
                  label="Your price (rupees a unit)"
                  hint="Fills now if the price is already there; otherwise it waits for it. The stop and target move with it."
                >
                  {(id) => (
                    <RupeeInput
                      id={id}
                      name="limit_price"
                      value={limitText}
                      onChange={setLimitText}
                    />
                  )}
                </Field>
              ) : null}
              <p className="text-fg-2 text-xs leading-snug">
                Stop-limit orders, time in force, post-only and reduce-only are not available yet.
                Your stop triggers on the <ExplainTerm term="mark_price">mark price</ExplainTerm>.
              </p>
            </div>
          </div>
        </section>

        {spec === undefined ? null : (
          <p className="text-fg-3 px-1 text-[13px]">
            Rather see it on a chart?{' '}
            <Link
              href={`/trade/chart/${spec.id}`}
              className="text-link hover:text-link-hover inline-flex min-h-11 items-center font-medium"
            >
              Open the chart instead →
            </Link>{' '}
            Same card, same checks, either way.
          </p>
        )}
      </div>

      <aside
        aria-label="Preview"
        data-kisa="ticket-preview"
        className="rounded-card border-line-strong bg-raised shadow-lift flex min-w-0 flex-col gap-4 border p-5"
      >
        <header className="flex flex-col gap-2.5">
          <div className="flex items-start gap-3">
            <AssetBadge instrument={instrument} />
            <div className="min-w-0 flex-1">
              <h2 className="text-[22px] font-bold leading-tight">
                {sized?.preview.title ?? `${name}, ${side === 'buy' ? 'up' : 'down'}`}
              </h2>
              <p className="text-fg-2 text-[13px]">Preview · live prices</p>
            </div>
            <Pill tone="neutral">Paper</Pill>
          </div>
        </header>

        {openNote === null ? null : <Callout tone="info">{openNote}</Callout>}

        {!limitReady ? (
          <Callout tone="info">Enter the price for your limit order, in rupees a unit.</Callout>
        ) : (
          <>
            {sized === null ? null : <StopAndTarget sized={sized} pending={pending} />}
            <SizedResult trade={trade} name={name} />
            {sized !== null && sized.preview.allowed ? (
              <WhereItCloses preview={sized.preview} />
            ) : null}
          </>
        )}

        {pending ? (
          <p role="status" className="text-fg-3 text-xs">
            Working out the new figures…
          </p>
        ) : null}

        <Link
          ref={reviewRef}
          href={reviewHref}
          data-kisa="ticket-review"
          aria-disabled={!canReview}
          className={`rounded-control bg-accent hover:bg-accent-deep shadow-go inline-flex min-h-12 items-center justify-center px-5 text-[15px] font-semibold text-white ${
            canReview ? '' : 'pointer-events-none opacity-50'
          }`}
        >
          Review
        </Link>
        <p className="text-fg-3 text-center text-xs">
          A preview. The card works the figures out again, and nothing is placed until you slide.
        </p>
        <Link
          href="/trade/chat"
          className="text-link hover:text-link-hover inline-flex min-h-11 items-center justify-center gap-2 text-[13px] font-medium"
        >
          <KisaFace size={22} />
          Ask Kisa about this trade →
        </Link>
      </aside>

      <TradeActionBar
        hidden={!canReview || reviewInView}
        label="Lose at the stop"
        figure={
          sized === null ? null : (
            <span className="text-risk">
              <MoneyText paise={sized.preview.maxLossPaise} whole round="up" />
            </span>
          )
        }
        action={
          <Link
            href={reviewHref}
            className="rounded-control bg-accent hover:bg-accent-deep shadow-go inline-flex min-h-12 shrink-0 items-center justify-center px-6 text-[15px] font-semibold text-white"
          >
            Review
          </Link>
        }
      />
    </div>
  );
}
