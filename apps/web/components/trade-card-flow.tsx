'use client';

import { useEffect, useState } from 'react';

import Link from 'next/link';

import { Callout, MarginModeToggle, MoneyText, TradeCard, type TradeCardData } from '@fortitude/ui';

import { AssetBadge } from '@/components/asset-badge';
import { BTN_GHOST, BTN_GO } from '@/components/onboarding/styles';
import { ExplainTerm, withExplainers } from '@/components/explain-term';
import { lossNote } from '@/components/loss-note';
import { useFirstVisitTour, type KisaTourStep } from '@/components/kisa';
import { LeverageLadderStep } from '@/components/leverage-ladder-step';
import { LeverageStep } from '@/components/leverage-step';
import { NudgeList } from '@/components/nudge-list';
import { TradeActionBar, useInViewById } from '@/components/trade-action-bar';
import { placeOrder, readPositions } from '@/lib/api/actions';
import { BrowserApiError, fetchNudges, fetchPreview, fetchRupeePrice } from '@/lib/api/browser';
import { blockSentence } from '@/lib/block-sentence';
import type { PlacedView, PositionRow } from '@/lib/api/decode/trade';
import { API_SYMBOL } from '@/lib/api/symbols';
import { findInstrument } from '@/lib/instruments';
import { usdPrice } from '@/lib/usd';
import { stopPriceFor } from '@/lib/stop-price';
import type {
  LeverageVariant,
  MarginMode,
  NudgeWire,
  OrderFlag,
  OrderType,
  PreviewResponse,
  Side,
  Tif,
} from '@/lib/contracts';

/**
 * The trade card (T1, S13) as the chart and the ticket reach it.
 *
 * One card, built by code, shared by every way to trade. The screen's whole job
 * is to render what `POST /api/v1/cards/preview` returned and to hand the
 * leverage choice back to it: changing a level rebuilds the card through the
 * engine rather than adjusting a figure here.
 *
 * Nudges sit above the slide and never block it (T12). The risk engine's one
 * sentence replaces the slide when a check fails (rule 5).
 */

export interface TradeDraft {
  instrument: string;
  side: Side;
  maxLossPaise: string;
  entry?: string;
  stop: string;
  target?: string;
  leverage: number;
  /** Isolated unless he chose cross; the card is rebuilt when he changes it. */
  marginMode?: MarginMode;
  orderType: OrderType;
  tif?: Tif;
  flags?: OrderFlag[];
  /** Where it came from, which is what the subtitle says. */
  from: 'chart' | 'ticket' | 'chat' | 'manual';
}

const SLIDE_ID = 'slide-to-place';

const SOURCE_WORDS: Record<TradeDraft['from'], string> = {
  chart: 'Your trade · from the chart',
  ticket: 'Your trade · from the ticket',
  chat: 'Your trade · from chat',
  manual: 'Your trade · manual',
};

export function toCard(preview: PreviewResponse, from: TradeDraft['from']): TradeCardData {
  return {
    title: preview.title,
    subtitle: SOURCE_WORDS[from],
    status: preview.allowed
      ? { label: 'Ready to place', tone: 'info' }
      : { label: 'Blocked', tone: 'danger' },
    maxLossPaise: preview.maxLossPaise,
    nearestSize: preview.nearestSize,
    maxGainPaise: preview.targetGainPaise,
    gapWarning: preview.gapWarning,
    costToHoldPaisePerDay: preview.fundingPerDayPaise,
    // Manual and chart cards are worded from a template, so nothing is amber.
    // A rule's or an agent's Why arrives AI-worded and renders amber instead.
    why: { text: preview.why, aiFilled: false },
    safety: { text: preview.safetyLine, protected: true },
    details: preview.details,
    expiresInSeconds: preview.expiresInSeconds,
  };
}

const CARD_TOUR: readonly KisaTourStep[] = [
  {
    el: 'article[aria-label^="Trade card"] .bg-risk-band',
    text: 'This is the most you can lose, after fees and a day of funding. The engine sizes the trade so it never goes past it.',
  },
  {
    el: 'section[aria-label="Where it closes"]',
    text: 'Where the trade closes itself: the stop with what it costs, the target with what it could make.',
  },
  {
    el: 'section[aria-label="Leverage"]',
    text: 'Leverage changes how much of your money is held, not what you lose at the stop.',
  },
  {
    el: 'article[aria-label^="Trade card"] footer',
    text: 'Slide to place it. The checks run again at that moment, and only you can slide.',
    yes: 'Done',
  },
];
type Placement =
  | { state: 'idle' }
  | { state: 'sending' }
  | { state: 'refused'; message: string; forChoice: string }
  | {
      state: 'placed';
      placed: PlacedView;
      readBack: PositionRow | null | 'unreadable';
      /** The fill's average in rupees a unit, when it could be priced. */
      averagePaise: string | null;
    };

/**
 * What the server says happened, in rupees first, and what the positions screen
 * would show. Contracts and dollar prices sit one tap behind (rule 1).
 *
 * The state comes from the api's `stop_status` when it sends it, and from
 * the fill count until it does: a limit order that is still waiting is one
 * honest state ("its stop is attached when it fills"), never "placed with its
 * stop" beside "stop not confirmed".
 */
export function PlacedOutcome({
  placed,
  readBack,
  averagePaise,
  preview,
}: {
  placed: PlacedView;
  readBack: PositionRow | null | 'unreadable';
  /** The average fill in rupees a unit (integer paise), worked out by the server. */
  averagePaise: string | null;
  preview: PreviewResponse;
}) {
  const stop = placed.stopStatus ?? (placed.protected ? 'in_place' : 'not_confirmed');
  const resting =
    placed.stopStatus === 'after_fill' ||
    (placed.stopStatus === null && placed.filledContracts === 0);
  const plural = placed.filledContracts === 1 ? '' : 's';
  const loss = <MoneyText paise={preview.maxLossPaise} whole round="up" />;

  const links = (
    <Link
      href="/positions"
      className="text-link hover:text-link-hover min-h-11 text-center text-sm font-medium leading-[44px]"
    >
      See it in Positions
    </Link>
  );

  if (resting) {
    return (
      <div className="flex flex-col gap-1.5" data-testid="placed-resting">
        <p className="text-up text-center font-medium">Your entry is waiting for its price.</p>
        <p className="text-fg-2 text-center text-[13px]">
          It buys at <MoneyText paise={preview.entryPaise} whole /> a unit. Its stop at{' '}
          <MoneyText paise={preview.stopPaise} whole /> is attached when it fills, and the most you
          can lose is {loss}.
        </p>
        {links}
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-1.5" data-testid="placed-filled">
      <p className="text-up text-center font-medium">
        {preview.title} is open
        {averagePaise === null ? (
          '.'
        ) : (
          <>
            {' at '}
            <MoneyText paise={averagePaise} whole /> a unit on average.
          </>
        )}
      </p>
      <p className="text-fg-2 text-center text-[13px]">
        {stop === 'in_place' ? (
          <>
            Your stop is in place at <MoneyText paise={preview.stopPaise} whole />. The most you can
            lose is {loss}.
          </>
        ) : (
          'Your stop is not confirmed yet. Check Positions.'
        )}
      </p>
      {readBack === 'unreadable' ? (
        <p className="text-amber text-center text-[13px]">
          Your positions could not be read back just now. Open Positions to check.
        </p>
      ) : readBack === null ? (
        <p className="text-amber text-center text-[13px]">
          It does not show in your open positions yet. Open Positions to check.
        </p>
      ) : (
        <p className="text-fg-2 text-center text-[13px]">
          Read back from your account:{' '}
          {readBack.marginPaise === null ? (
            'margin held not known'
          ) : (
            <>
              <MoneyText paise={readBack.marginPaise} whole /> held as margin
            </>
          )}
          .
        </p>
      )}
      <details className="text-fg-3 text-center text-xs">
        <summary className="min-h-11 cursor-pointer leading-[44px]">Details</summary>
        <p className="num">
          {placed.filledContracts} contract{plural}
          {placed.averageEntry === null ? '' : ` at $${usdPrice(placed.averageEntry)} average`}
          {readBack !== null && readBack !== 'unreadable' ? `, ${readBack.contracts} open` : ''}
        </p>
      </details>
      {links}
    </div>
  );
}

/**
 * After the slide: a short sheet with the result and the next step, so the
 * outcome is not three screens down the card (U16). The card keeps its own
 * full outcome under the slide; closing the sheet leaves him there.
 */
export function PlacedSheet({
  placed,
  preview,
  onClose,
}: {
  placed: PlacedView;
  preview: PreviewResponse;
  onClose: () => void;
}) {
  const resting =
    placed.stopStatus === 'after_fill' ||
    (placed.stopStatus === null && placed.filledContracts === 0);
  const stop = placed.stopStatus ?? (placed.protected ? 'in_place' : 'not_confirmed');
  return (
    <div
      role="dialog"
      aria-modal="false"
      aria-labelledby="placed-sheet-h"
      data-testid="placed-sheet"
      className="pointer-events-none fixed inset-x-0 bottom-0 z-40 flex justify-center px-3 pb-[calc(env(safe-area-inset-bottom)+76px)] sm:pb-6"
    >
      <div className="bg-raised border-line shadow-lift rounded-card pointer-events-auto w-full max-w-[440px] border p-5">
        <p id="placed-sheet-h" className="text-up font-semibold">
          {resting ? 'Your entry is waiting for its price' : 'Your trade is open'}
        </p>
        <p className="mt-1 text-[22px] font-bold leading-tight">{preview.title}</p>
        <dl className="mt-3 grid grid-cols-[1fr_auto] gap-y-1 text-sm">
          <dt className="text-fg-2">
            {stop === 'in_place'
              ? 'Stop in place'
              : resting
                ? 'Stop when it fills'
                : 'Stop not confirmed yet'}
          </dt>
          <dd className="num text-down text-right font-semibold">
            −<MoneyText paise={preview.maxLossPaise} whole round="up" />
          </dd>
          {preview.targetPaise === undefined ? null : (
            <>
              <dt className="text-fg-2">Target</dt>
              <dd className="num text-up text-right font-semibold">
                +<MoneyText paise={preview.targetGainPaise} whole round="down" />
              </dd>
            </>
          )}
        </dl>
        <div className="mt-4 flex flex-col gap-2">
          <Link href="/positions" className={BTN_GO}>
            See it in Positions
          </Link>
          <Link href="/trade/ticket" className={BTN_GHOST}>
            Place another trade
          </Link>
          <button
            type="button"
            onClick={onClose}
            className="text-fg-2 hover:text-fg min-h-11 text-sm font-medium"
          >
            Stay on this card
          </button>
        </div>
      </div>
    </div>
  );
}

/**
 * Where the trade closes itself, in rupees, from the card's own figures: the
 * target with what it could make, the entry, and the stop with the most he can
 * lose. Prices are the api's rupees per unit at the card's rate (dollars sit in
 * the card's Details); nothing is converted or worked out here.
 */
export function WhereItCloses({
  preview,
  note,
}: {
  preview: PreviewResponse;
  /** An extra line under the ladder, e.g. where its starting values came from. */
  note?: string;
}) {
  const up = preview.side === 'buy';
  const figures = { maxLossPaise: preview.maxLossPaise };
  const rows = [
    preview.targetPaise === undefined
      ? null
      : {
          key: 'target',
          name: 'Target',
          price: preview.targetPaise,
          outcome: (
            <span className="text-up">
              +<MoneyText paise={preview.targetGainPaise} whole round="down" />
            </span>
          ),
        },
    {
      key: 'entry',
      name: 'Entry',
      price: preview.entryPaise,
      outcome: <span className="text-fg-3">{preview.rests ? 'waits for its price' : 'now'}</span>,
    },
    {
      key: 'stop',
      name: 'Stop',
      price: preview.stopPaise,
      outcome: (
        <span className="text-down">
          −<MoneyText paise={preview.maxLossPaise} whole round="up" />
        </span>
      ),
    },
  ].filter((r) => r !== null);
  // A sell's target sits below the entry, so the ladder reads top to bottom by price.
  const ordered = up ? rows : [...rows].reverse();
  return (
    <section aria-label="Where it closes" className="panel p-4">
      <h2 className="text-fg-3 mb-2 text-xs font-semibold uppercase tracking-[0.08em]">
        Where it closes
      </h2>
      <ul className="flex flex-col">
        {ordered.map((r) => (
          <li
            key={r.key}
            className="border-line flex min-h-11 items-center gap-3 border-t text-[14px] first:border-t-0"
          >
            <span
              aria-hidden="true"
              className={`size-2.5 shrink-0 rounded-full ${
                r.key === 'target' ? 'bg-gain' : r.key === 'stop' ? 'bg-risk' : 'bg-fg'
              }`}
            />
            <span className="text-fg-2 w-14 font-medium">{r.name}</span>
            <span className="num text-fg">
              <MoneyText paise={r.price} whole />
            </span>
            <span className="num ml-auto whitespace-nowrap font-semibold">{r.outcome}</span>
          </li>
        ))}
      </ul>
      <p className="text-fg-2 mt-2 text-[13px] leading-snug">
        The stop closes it by itself when the{' '}
        <ExplainTerm term="mark_price" figures={figures}>
          mark price
        </ExplainTerm>{' '}
        reaches it, so one odd trade cannot set it off.
      </p>
      {note === undefined ? null : <p className="text-fg-3 mt-1.5 text-xs leading-snug">{note}</p>}
    </section>
  );
}

/**
 * How the two loss figures on the card relate (the stop is the plan; the forced
 * close is the worst case if the stop cannot fill), and which margin mode to
 * start with. Both rupee figures are the engine's, from the chosen mode's row.
 */
export function ForcedCloseGuide({
  preview,
  mode,
}: {
  preview: PreviewResponse;
  mode: MarginMode;
}) {
  const option = preview.marginModes.find((m) => m.mode === mode);
  return (
    <div
      data-testid="forced-close-guide"
      className="rounded-kisa bg-high text-fg-2 flex flex-col gap-1.5 px-3.5 py-3 text-[13px] leading-snug"
    >
      <p>
        <b className="text-fg">The stop is the plan.</b> If it fills, you lose about{' '}
        <MoneyText paise={preview.maxLossPaise} whole round="up" />.
      </p>
      <p>
        <b className="text-fg">A forced close is the worst case.</b> It only happens if the price
        jumps past your stop and the stop cannot fill
        {option === undefined ? (
          '.'
        ) : (
          <>
            , and then up to <MoneyText paise={option.forcedCloseCanCostPaise} whole round="up" />{' '}
            could go.
          </>
        )}
      </p>
      <p>
        Isolated keeps that to this trade’s own money, so it is where we start. Cross puts more of
        your account behind the trade; pick it only if you want that.
      </p>
    </div>
  );
}

/**
 * On a phone the slide is two screens down. This bar keeps the rupee risk in
 * sight and takes him to the slide; it is gone once the slide is on screen, and
 * it does not place anything: only the slide can.
 */
function SlideJumpBar({
  maxLossPaise,
  done,
  blocked,
  rebind,
}: {
  maxLossPaise: string;
  done: boolean;
  blocked: boolean;
  rebind: unknown;
}) {
  const slideInView = useInViewById(SLIDE_ID, rebind);
  return (
    <TradeActionBar
      hidden={slideInView || done || blocked}
      label="Most you can lose on this trade"
      figure={
        <span className="text-risk">
          <MoneyText paise={maxLossPaise} whole round="up" />
        </span>
      }
      action={
        <button
          type="button"
          onClick={() =>
            document
              .getElementById(SLIDE_ID)
              ?.scrollIntoView({ behavior: 'smooth', block: 'center' })
          }
          className="rounded-control bg-accent hover:bg-accent-deep shadow-go min-h-12 shrink-0 px-5 text-[15px] font-semibold text-white"
        >
          Go to the slide
        </button>
      }
    />
  );
}

export function TradeCardFlow({
  draft,
  variant = 'fallback',
  capitalPaise,
  equityPaise,
  inUsePaise,
}: {
  draft: TradeDraft;
  variant?: LeverageVariant;
  capitalPaise?: string;
  /** The account figures the ladder is drawn from, integer paise. */
  equityPaise?: string;
  inUsePaise?: string;
}) {
  const [leverage, setLeverage] = useState(draft.leverage);
  const [marginMode, setMarginMode] = useState<MarginMode>(draft.marginMode ?? 'isolated');
  // Variant D: picking a row sets the stop that row forces. Null until he picks.
  const [ladderPick, setLadderPick] = useState<{ level: number; stop: string } | null>(null);
  const stop = ladderPick?.stop ?? draft.stop;
  const [preview, setPreview] = useState<PreviewResponse | null>(null);
  const [nudges, setNudges] = useState<NudgeWire[]>([]);
  const [cancelled, setCancelled] = useState(false);
  // The api's own sentence when it gave one (a stop on the wrong side), else a plain default.
  const [failed, setFailed] = useState<string | null>(null);
  const [placement, setPlacement] = useState<Placement>({ state: 'idle' });
  const [sheetClosed, setSheetClosed] = useState(false);
  // A changed choice is a different card: an old refusal no longer applies.
  const choice = `${leverage}|${marginMode}|${stop}`;
  useFirstVisitTour('trade-card', CARD_TOUR);

  useEffect(() => {
    let live = true;
    fetchPreview({
      instrument: draft.instrument,
      side: draft.side,
      maxLossPaise: draft.maxLossPaise,
      entry: draft.entry,
      stop,
      target: draft.target,
      leverage,
      marginMode,
      orderType: draft.orderType,
      tif: draft.tif,
      flags: draft.flags,
    })
      .then((data) => {
        if (live) setPreview(data);
      })
      .catch((error: unknown) => {
        if (live) {
          setFailed(
            error instanceof BrowserApiError && error.detail
              ? error.detail
              : 'This card could not be priced. Build a new one.',
          );
        }
      });
    return () => {
      live = false;
    };
  }, [
    draft.instrument,
    draft.side,
    draft.maxLossPaise,
    draft.entry,
    stop,
    draft.target,
    draft.orderType,
    draft.tif,
    draft.flags,
    leverage,
    marginMode,
  ]);

  // Asked once the engine has saved this card, so the server can read the card
  // it is judging and hold that card if he chooses to wait.
  const cardId = preview?.cardId;
  useEffect(() => {
    if (cardId === undefined) return;
    let live = true;
    fetchNudges({
      instrument: draft.instrument,
      side: draft.side,
      maxLossPaise: draft.maxLossPaise,
      source: draft.from === 'chart' ? 'chart' : 'manual',
      context: { cardId, newStop: stop },
    })
      .then((data) => {
        if (live) setNudges(data.nudges);
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [draft.instrument, draft.side, draft.maxLossPaise, draft.from, cardId, stop]);

  if (cancelled) {
    return (
      <Callout tone="info">
        Card dropped. Nothing was sent. Build another whenever you like.
      </Callout>
    );
  }

  if (failed !== null) {
    return <Callout tone="warning">{failed}</Callout>;
  }

  if (preview === null) {
    return <p className="text-fg-3 text-sm">Building your card…</p>;
  }

  return (
    <div className="max-[47.5rem]:pb-24 flex flex-col gap-5 lg:grid lg:grid-cols-[minmax(0,460px)_minmax(0,1fr)] lg:items-start">
      {placement.state === 'placed' && !sheetClosed ? (
        <PlacedSheet
          placed={placement.placed}
          preview={preview}
          onClose={() => setSheetClosed(true)}
        />
      ) : null}
      {/* One tall column, as in the design: the card, then where it closes
          directly under its Why and Safety lines. */}
      <div className="flex min-w-0 flex-col gap-3">
        <TradeCard
          footerId={SLIDE_ID}
          beforeSlide={
            <WhereItCloses
              preview={preview}
              note="Stop and target start a normal day's move away, worked out by code and not by AI. Change them on the ticket or the chart."
            />
          }
          card={toCard(preview, draft.from)}
          badge={<AssetBadge instrument={draft.instrument} />}
          priceLine={
            <>
              {preview.orderType === 'limit' ? 'Your price ' : 'Now '}
              <MoneyText paise={preview.entryPaise} whole /> a unit · live prices
            </>
          }
          lossNote={lossNote(preview, (text) =>
            withExplainers(text, {
              fundingPerDayPaise: preview.fundingPerDayPaise,
              marginPaise: preview.marginPaise,
              maxLossPaise: preview.maxLossPaise,
            }),
          )}
          explainText={(text) =>
            withExplainers(text, {
              fundingPerDayPaise: preview.fundingPerDayPaise,
              marginPaise: preview.marginPaise,
              maxLossPaise: preview.maxLossPaise,
            })
          }
          pending={preview.marginMode !== marginMode}
          sending={placement.state === 'sending'}
          refusal={
            placement.state === 'refused' && placement.forChoice === choice
              ? placement.message
              : undefined
          }
          outcome={
            placement.state === 'placed' ? (
              <PlacedOutcome
                placed={placement.placed}
                readBack={placement.readBack}
                averagePaise={placement.averagePaise}
                preview={preview}
              />
            ) : undefined
          }
          onApprove={() => {
            if (placement.state === 'sending' || placement.state === 'placed') return;
            if (preview.cardId === undefined) {
              setPlacement({
                state: 'refused',
                message: 'This card was not saved, so it cannot be placed. Build a new one.',
                forChoice: choice,
              });
              return;
            }
            setPlacement({ state: 'sending' });
            void placeOrder(preview.cardId).then(async (result) => {
              if (!result.ok) {
                setPlacement({ state: 'refused', message: result.message, forChoice: choice });
                return;
              }
              const symbol = API_SYMBOL[draft.instrument];
              const [rows, averagePaise] = await Promise.all([
                readPositions(),
                result.value.averageEntry === null
                  ? Promise.resolve(null)
                  : fetchRupeePrice(draft.instrument, result.value.averageEntry),
              ]);
              setPlacement({
                state: 'placed',
                averagePaise,
                placed: result.value,
                readBack:
                  rows === null ? 'unreadable' : (rows.find((r) => r.symbol === symbol) ?? null),
              });
            });
          }}
          blockReason={
            variant === 'D' && ladderPick === null
              ? 'Pick a leverage below. It sets your stop.'
              : blockSentence(preview)
          }
          marginMode={
            // In variant D the toggle moves out of the card and sits above the
            // ladder: the mode is chosen first and the ladder is drawn for it.
            // Leaving it here as well would put two controls for one choice on
            // one screen.
            variant === 'D' ? undefined : (
              <>
                <ForcedCloseGuide preview={preview} mode={marginMode} />
                <div className="h-3" />
                <MarginModeToggle
                  value={marginMode}
                  choices={preview.marginModes}
                  sameInBoth={preview.sameInBoth}
                  direction={draft.side === 'buy' ? 'below' : 'above'}
                  pending={preview.marginMode !== marginMode}
                  onChange={setMarginMode}
                  legend={
                    <ExplainTerm term="margin_mode" figures={{ marginPaise: preview.marginPaise }}>
                      Margin mode
                    </ExplainTerm>
                  }
                />
              </>
            )
          }
          nudges={
            // Only before the slide, and only on a card that can still be placed:
            // a late-night note after the trade is open, or on a blocked card, is noise.
            nudges.length === 0 || placement.state === 'placed' || !preview.allowed ? undefined : (
              <NudgeList
                nudges={nudges}
                cardId={preview.cardId}
                onCancel={() => setCancelled(true)}
              />
            )
          }
        />
      </div>
      <div className="flex min-w-0 flex-col gap-3">
        {variant === 'D' ? (
          <>
            <ForcedCloseGuide preview={preview} mode={marginMode} />
            <MarginModeToggle
              value={marginMode}
              choices={preview.marginModes}
              sameInBoth={preview.sameInBoth}
              direction={draft.side === 'buy' ? 'below' : 'above'}
              pending={preview.marginMode !== marginMode}
              onChange={setMarginMode}
              legend={
                <ExplainTerm term="margin_mode" figures={{ marginPaise: preview.marginPaise }}>
                  Margin mode
                </ExplainTerm>
              }
            />
            <LeverageLadderStep
              instrument={draft.instrument}
              side={draft.side}
              stop={stop}
              entry={draft.entry}
              maxLossPaise={draft.maxLossPaise}
              capitalPaise={capitalPaise}
              equityPaise={equityPaise}
              inUsePaise={inUsePaise}
              marginMode={marginMode}
              selected={ladderPick?.level ?? null}
              onSelect={(level, hundredths) => {
                const tick = findInstrument(draft.instrument)?.tickSize;
                const next =
                  tick === undefined
                    ? null
                    : stopPriceFor(preview.entry, draft.side, hundredths, tick);
                if (next === null) return;
                setLadderPick({ level, stop: next });
                setLeverage(level);
              }}
            />
          </>
        ) : (
          <LeverageStep
            instrument={draft.instrument}
            side={draft.side}
            stop={draft.stop}
            entry={draft.entry}
            maxLossPaise={draft.maxLossPaise}
            capitalPaise={capitalPaise}
            variant={variant}
            value={leverage}
            onChange={setLeverage}
          />
        )}
        <Callout tone="info">
          Nothing is placed until you slide. The engine runs its checks again at that moment, and a
          block gives you one sentence and sends nothing.
        </Callout>
      </div>
      <SlideJumpBar
        maxLossPaise={preview.maxLossPaise}
        done={placement.state === 'placed' || placement.state === 'sending'}
        blocked={!preview.allowed}
        rebind={preview.cardId}
      />
    </div>
  );
}
