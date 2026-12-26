'use client';

import { useEffect, useId, useState, type ReactNode } from 'react';

import { AmberValue } from './amber-value';
import { Callout } from './callout';
import { LabelledRow } from './labelled-row';
import { describeCostToHold, formatRupees, type PaiseInput } from './money';
import { MoneyText } from './money-text';
import { Pill, type PillTone } from './pill';
import { SlideToConfirm } from './slide-to-confirm';

/**
 * The view model of `trade_card.v1` that the card draws. Rupee figures are
 * integer paise computed by the server; the dollar and contract rows arrive
 * already formatted. Nothing here is calculated in the browser (R10).
 */
export interface TradeCardData {
  /** "Gold, up" */
  title: string;
  /** "Your trade · manual" */
  subtitle: string;
  status: { label: string; tone: PillTone };
  /** Rounded UP to the rupee when shown. */
  maxLossPaise: PaiseInput;
  /** "(nearest size)" is shown when the size was rounded 1% or more. */
  nearestSize?: boolean;
  /** Rounded DOWN to the rupee when shown. */
  maxGainPaise: PaiseInput;
  /** Shown when held through a US close or a weekend. */
  gapWarning?: string;
  costToHoldPaisePerDay: PaiseInput;
  why: { text: string; aiFilled: boolean };
  /** `protected`: a stop is attached and will rest with the venue once filled. */
  safety: { text: string; protected: boolean };
  /**
   * "Behind a tap": contracts, leverage, dollar prices, fees. A row carries
   * either pre-formatted `value` text or integer `paise`, so a rupee figure in
   * the details is rendered by `<MoneyText/>` too and never formatted by hand.
   */
  details: {
    key: string;
    value?: string;
    paise?: PaiseInput;
    /** How a whole-rupee figure rounds; a fee rounds up, the way its headline adds it. */
    round?: 'up' | 'down';
    aiFilled?: boolean;
  }[];
  /** Seconds until the card expires. */
  expiresInSeconds: number;
}

export interface TradeCardProps {
  card: TradeCardData;
  /** Start with "Details" open (the opened state of S13). */
  defaultOpen?: boolean;
  /**
   * Nudges (T12), shown above the slide. They are soft: nothing here blocks,
   * and the card stays approvable while one is on screen.
   */
  nudges?: ReactNode;
  /** The margin-mode toggle, between the rows and the details. */
  marginMode?: ReactNode;
  /**
   * True while the card is being rebuilt for a changed choice. The figures on
   * screen belong to the old choice, so there is no slide until the new card
   * arrives: nothing can be placed on a card that no longer matches the toggle.
   */
  pending?: boolean;
  /**
   * The risk engine's one plain sentence (rule 5). While it is set there is no
   * slide at all, because nothing can be sent.
   */
  blockReason?: string;
  /**
   * Called when he slides. The card never decides what happened: it shows
   * `sending` while the parent waits for the server, then `outcome` or
   * `refusal` exactly as the parent hands them back.
   */
  onApprove?: () => void;
  /** True between the slide and the server's answer. No second slide meanwhile. */
  sending?: boolean;
  /** What the server confirmed, in place of the slide. Never set from a request. */
  outcome?: ReactNode;
  /** The server's one sentence when it refused. The slide stays, state unchanged. */
  refusal?: string;
  /**
   * Draws a piece of the card's own words with any terms explained (T7): the
   * screen passes a function that wraps "leverage", "funding" and the like in
   * a tap-to-explain control. Applied to the safety line, the hero's sub-line,
   * the cost-to-hold note and the details' keys. Without it the words are
   * drawn as they are.
   */
  explainText?: (text: string) => ReactNode;
  /** The asset badge beside the title ("Au"). */
  badge?: ReactNode;
  /** A line under the subtitle, e.g. "Now ₹2,08,617 a unit · live prices". */
  priceLine?: ReactNode;
  /**
   * What is inside "most you can lose", e.g. "includes ₹18 fees with GST +
   * ₹11 for a day's funding", built from server figures. Replaces the words
   * "after fees and a day's funding" when given.
   */
  lossNote?: ReactNode;
  /**
   * Shown between the details and the slide: where the trade closes itself.
   * The slide is the last thing on the card, after everything it commits to.
   */
  beforeSlide?: ReactNode;
  /** An id on the slide area, so a screen can scroll to it. */
  footerId?: string;
}

const asIs = (text: string): ReactNode => text;

function clock(seconds: number): string {
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return `${m}:${s.toString().padStart(2, '0')}`;
}

/**
 * S13, the central object. One card, built by code, shared by every way to
 * trade. The slide stays disabled until each AI-filled value is confirmed.
 */
export function TradeCard({
  card,
  defaultOpen = false,
  nudges,
  marginMode,
  pending = false,
  blockReason,
  onApprove,
  sending = false,
  outcome,
  refusal,
  explainText = asIs,
  badge,
  priceLine,
  lossNote,
  beforeSlide,
  footerId,
}: TradeCardProps) {
  const [open, setOpen] = useState(defaultOpen);
  const [confirmed, setConfirmed] = useState<ReadonlySet<string>>(new Set());
  const [secondsLeft, setSecondsLeft] = useState(card.expiresInSeconds);
  const detailsId = useId();

  useEffect(() => {
    const timer = setInterval(() => setSecondsLeft((s) => Math.max(0, s - 1)), 1000);
    return () => clearInterval(timer);
  }, []);

  const confirm = (id: string) => setConfirmed((prev) => new Set(prev).add(id));
  const amberIds = [
    ...(card.why.aiFilled ? ['why'] : []),
    ...card.details.filter((d) => d.aiFilled).map((d) => `detail:${d.key}`),
  ];
  const unconfirmed = amberIds.filter((id) => !confirmed.has(id)).length;
  const expired = secondsLeft === 0;

  const lossText = formatRupees(card.maxLossPaise, { whole: true, round: 'up' });
  // A card the risk engine refuses is not dressed as a trade: the hero gives
  // the one sentence, and no profit figure is shown for something that cannot
  // be placed.
  const blocked = card.status.tone === 'danger' && blockReason !== undefined;

  return (
    <article
      aria-label={`Trade card: ${card.title}`}
      className="rounded-card border-line-strong bg-raised shadow-lift w-full max-w-[460px] overflow-hidden border"
    >
      <header className="flex items-start justify-between gap-3 px-5 pb-3 pt-5">
        <div className="flex min-w-0 items-start gap-3">
          {badge}
          <div className="min-w-0">
            <h2 className="text-[22px] font-bold leading-tight">{card.title}</h2>
            <p className="text-fg-2 text-[13px]">{card.subtitle}</p>
            {priceLine === undefined ? null : <p className="text-fg-2 text-[13px]">{priceLine}</p>}
          </div>
        </div>
        <Pill tone={card.status.tone}>{card.status.label}</Pill>
      </header>

      {/* Consequences first: what he can lose, framed, then what he could make. */}
      <div className="flex flex-col gap-2.5 px-5">
        {blocked ? (
          <div role="alert" className="rounded-kisa bg-risk-band px-[18px] py-4">
            <p className="text-down text-xs font-semibold uppercase tracking-[0.06em]">
              Cannot be placed as it is
            </p>
            <p className="text-down mt-1 text-[15px] font-medium leading-snug">{blockReason}</p>
            <p className="text-fg-2 mt-1 text-xs">Change the trade and it is checked again.</p>
          </div>
        ) : (
          <div className="rounded-kisa bg-risk-band px-[18px] py-4">
            <p className="text-down text-xs font-semibold uppercase tracking-[0.06em]">
              Most you can lose on this trade
            </p>
            <p className="text-risk money text-[34px] leading-tight">
              <MoneyText paise={card.maxLossPaise} whole round="up" />
            </p>
            <p className="text-fg-2 text-xs">
              {lossNote ?? explainText("after fees and a day's funding")}
              {card.nearestSize ? ' (nearest size)' : ''}
            </p>
          </div>
        )}
        <div className={blocked ? 'hidden' : 'grid grid-cols-2 gap-2.5'}>
          <div className="rounded-kisa bg-protected-bg px-4 py-3">
            <p className="text-up text-xs font-semibold uppercase tracking-[0.06em]">
              What you could make
            </p>
            <p className="text-fg money text-[22px] leading-tight">
              <MoneyText paise={card.maxGainPaise} whole round="down" />
            </p>
            <p className="text-fg-2 text-xs">at your target</p>
          </div>
          <div className="rounded-kisa bg-high px-4 py-3">
            <p className="text-fg-2 text-xs font-semibold uppercase tracking-[0.06em]">
              Cost to hold
            </p>
            <p className="text-fg money text-[17px] leading-snug">
              {describeCostToHold(card.costToHoldPaisePerDay)}
            </p>
            <p className="text-fg-2 text-xs">{explainText('funding, from live rates')}</p>
          </div>
        </div>
      </div>

      <div className="px-5 pt-3">
        {card.gapWarning ? (
          <Callout tone="warning" icon="clock" className="mb-2">
            {card.gapWarning}
          </Callout>
        ) : null}

        <dl>
          <LabelledRow label="Why">
            {card.why.aiFilled ? (
              <AmberValue
                label="Why"
                confirmed={confirmed.has('why')}
                onConfirm={() => confirm('why')}
              >
                {card.why.text}
              </AmberValue>
            ) : (
              card.why.text
            )}
          </LabelledRow>
          <LabelledRow label="Safety">
            {card.safety.protected ? (
              <Pill tone="protected" className="mr-2">
                Protected
              </Pill>
            ) : null}
            {explainText(card.safety.text)}
          </LabelledRow>
        </dl>

        {marginMode ? <div className="border-line border-t py-3">{marginMode}</div> : null}

        <button
          type="button"
          aria-expanded={open}
          aria-controls={detailsId}
          onClick={() => setOpen((o) => !o)}
          className="text-link hover:text-link-hover min-h-11 text-sm font-medium"
        >
          Details: contracts, leverage, $ prices, fees {open ? '▴' : '▾'}
        </button>
        {open ? (
          <dl id={detailsId} className="rounded-kisa bg-high mb-3 px-4 py-1">
            {card.details.map((d) => {
              const body =
                d.paise === undefined ? (
                  (d.value ?? '—')
                ) : (
                  <MoneyText paise={d.paise} whole round={d.round} />
                );
              return (
                <LabelledRow key={d.key} label={explainText(d.key)} mono>
                  {d.aiFilled ? (
                    <AmberValue
                      label={d.key}
                      confirmed={confirmed.has(`detail:${d.key}`)}
                      onConfirm={() => confirm(`detail:${d.key}`)}
                    >
                      {body}
                    </AmberValue>
                  ) : (
                    body
                  )}
                </LabelledRow>
              );
            })}
          </dl>
        ) : (
          <div id={detailsId} hidden />
        )}
      </div>

      {beforeSlide ? <div className="px-5 pb-3">{beforeSlide}</div> : null}

      <footer id={footerId} className="border-line bg-surface border-t px-5 pb-5 pt-4">
        {nudges ? <div className="mb-3 flex flex-col gap-2">{nudges}</div> : null}
        {pending ? (
          <p role="status" className="text-fg-2 text-center text-sm">
            Updating your card…
          </p>
        ) : blockReason !== undefined ? (
          <p role="status" className="text-down text-center text-sm">
            {blocked ? 'Nothing can be placed until this is fixed.' : blockReason}
          </p>
        ) : expired ? (
          <p role="status" className="text-amber text-center text-sm">
            This card expired. Build a new one.
          </p>
        ) : outcome !== undefined ? (
          <div role="status" className="text-sm">
            {outcome}
          </div>
        ) : sending ? (
          <p role="status" className="text-fg-2 text-center text-sm">
            Placing…
          </p>
        ) : (
          <>
            {refusal !== undefined ? (
              <p role="alert" className="text-down mb-2 text-center text-sm">
                {refusal}
              </p>
            ) : null}
            <SlideToConfirm
              label={`Slide to place · ${lossText} at risk`}
              disabled={unconfirmed > 0}
              disabledReason={
                unconfirmed > 0
                  ? `Confirm the ${unconfirmed} amber value${unconfirmed > 1 ? 's' : ''} first.`
                  : undefined
              }
              onConfirm={() => onApprove?.()}
            />
            <p className="num text-fg-3 mt-2 text-center text-xs">
              Expires in {clock(secondsLeft)}
            </p>
          </>
        )}
      </footer>
    </article>
  );
}
