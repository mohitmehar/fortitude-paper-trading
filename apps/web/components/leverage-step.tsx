'use client';

import { useEffect, useState } from 'react';

import { Callout, MoneyText } from '@fortitude/ui';

import { ExplainTerm } from '@/components/explain-term';
import { fetchLeverageContext } from '@/lib/api/browser';
import type { LeverageContextResponse, LeverageVariant, Side } from '@/lib/contracts';

/**
 * The leverage step (T1) — **the shared plumbing only**.
 *
 * Q5: the A/B test that decides how a first-timer picks leverage has not run,
 * and this build does not pick a winner. One endpoint answers all four
 * renderers, and the default is the fallback spec 04 names for "winner not
 * chosen": a plain list of levels with margin and buffer, and no odds line.
 *
 * The three options are thin mocks over the same data, so the test can be run
 * on the real figures:
 *
 * - **A, stake slip** — capital in, rupees held out.
 * - **B, pick a stop and see how often it was hit** — the counts, as counts.
 * - **C, one risk word and a safety buffer** — three words over the levels,
 *   with the words left unnamed until the test says what they should be.
 *
 * What leverage does **not** change is the trade: the rupees he accepts losing
 * and the stop fix the contracts between them. Only the margin held and the
 * forced-close distance move, and the panel says so in those words.
 */

export interface LeverageStepProps {
  instrument: string;
  side: Side;
  stop: string;
  entry?: string;
  maxLossPaise: string;
  capitalPaise?: string;
  variant?: LeverageVariant;
  value: number;
  onChange: (level: number) => void;
  /**
   * Wait this long after the last change before asking. The Simple trade
   * screen and the chart change the stop as he types or drags, and each ask
   * builds a card per level; the review card asks once, at once.
   */
  delayMs?: number;
  /**
   * `card` (the review card's panel, the default) or `steps` (the design's
   * ladder on Simple trade and the chart, under a step label of the page's).
   */
  look?: 'card' | 'steps';
}

export function LeverageStep({
  instrument,
  side,
  stop,
  entry,
  maxLossPaise,
  capitalPaise,
  variant = 'fallback',
  value,
  onChange,
  delayMs = 0,
  look = 'card',
}: LeverageStepProps) {
  // Kept with the trade it was asked for, so a switch of market or side never
  // shows the last one's levels.
  const [answer, setAnswer] = useState<{ key: string; context: LeverageContextResponse } | null>(
    null,
  );
  const [failedFor, setFailedFor] = useState<string | null>(null);
  const tradeKey = `${instrument}|${side}`;

  useEffect(() => {
    let live = true;
    const ask = () =>
      fetchLeverageContext({
        instrument,
        side,
        stop,
        entry,
        maxLossPaise,
        capitalPaise,
        variant,
      })
        .then((data) => {
          if (!live) return;
          setAnswer({ key: `${instrument}|${side}`, context: data });
          setFailedFor(null);
        })
        .catch(() => {
          if (live) setFailedFor(`${instrument}|${side}`);
        });
    const timer = delayMs > 0 ? setTimeout(ask, delayMs) : null;
    if (timer === null) void ask();
    return () => {
      live = false;
      if (timer !== null) clearTimeout(timer);
    };
  }, [instrument, side, stop, entry, maxLossPaise, capitalPaise, variant, delayMs]);

  const context = answer?.key === tradeKey ? answer.context : null;

  if (context === null && failedFor === tradeKey) {
    return (
      <section aria-label="Leverage" className="panel p-4">
        <Callout tone="warning">
          The leverage choices could not be loaded. Try again shortly.
        </Callout>
      </section>
    );
  }

  if (context === null) {
    return (
      <section aria-label="Leverage" className="panel p-4">
        <p className="text-fg-3 text-[13px]">Working out your levels…</p>
      </section>
    );
  }

  if (context.blocked !== undefined) {
    return (
      <section aria-label="Leverage" className="panel p-4">
        <Callout tone="warning">{context.blocked}</Callout>
      </section>
    );
  }

  if (look === 'steps') {
    // The design's ladder (`trade.html`, step 5): the level, what stays in the
    // account, and how far the forced close is. The engine's figures only.
    const moves = side === 'buy' ? 'falls' : 'rises';
    return (
      <section aria-label="Leverage">
        <fieldset>
          <legend className="sr-only">Leverage level</legend>
          <ul className="flex flex-col gap-2">
            {context.levels.map((level) => (
              <li key={level.level}>
                <label
                  className={`rounded-control bg-surface has-checked:border-fg has-checked:shadow-[0_0_0_3px_var(--color-paper-2)] has-focus-visible:outline-link has-focus-visible:outline-2 grid min-h-12 grid-cols-[44px_minmax(0,1fr)_auto] items-center gap-3 border-[1.5px] px-3.5 py-2.5 ${
                    level.allowed
                      ? 'border-line cursor-pointer'
                      : 'border-line cursor-not-allowed opacity-45'
                  }`}
                >
                  <input
                    type="radio"
                    name="leverage"
                    value={level.level}
                    checked={value === level.level}
                    disabled={!level.allowed}
                    onChange={() => onChange(level.level)}
                    className="sr-only"
                  />
                  <span className="text-[20px] font-bold">{level.level}x</span>
                  <span className="text-[14px]">
                    <MoneyText paise={level.marginPaise} whole /> of yours held
                  </span>
                  <span className="text-fg-2 text-right text-[13px]">
                    <b className="text-fg block text-[15px]">{level.forcedCloseDistancePct}</b>
                    forced close if it {moves}
                  </span>
                  {/* Why a level cannot be picked, on its own line so a phone
                      keeps the figures above readable. */}
                  {level.allowed ? null : (
                    <span className="text-amber col-span-3 text-xs leading-snug">
                      {level.reason}
                    </span>
                  )}
                </label>
              </li>
            ))}
          </ul>
        </fieldset>
        <p className="text-fg-2 mt-2 text-[13px] leading-snug">
          Higher{' '}
          <ExplainTerm term="leverage" figures={{ maxLossPaise }}>
            leverage
          </ExplainTerm>{' '}
          holds less of your money and brings the{' '}
          <ExplainTerm term="forced_close">forced close</ExplainTerm> closer. It never changes the
          most you can lose.
        </p>
      </section>
    );
  }

  return (
    <section aria-label="Leverage" className="panel p-4">
      <h2 className="text-fg-3 text-xs font-semibold uppercase tracking-[0.08em]">
        How much of your money goes in
      </h2>
      <p className="text-fg-2 mt-1.5 text-[13px] leading-snug">
        The same {context.contracts} contract{context.contracts === '1' ? '' : 's'} either way.{' '}
        <ExplainTerm term="leverage" figures={{ maxLossPaise }}>
          Leverage
        </ExplainTerm>{' '}
        changes only what the account holds and how far a{' '}
        <ExplainTerm term="forced_close">forced close</ExplainTerm> sits, never above 5x.
      </p>

      <fieldset className="mt-3">
        <legend className="sr-only">Leverage level</legend>
        <ul className="flex flex-col gap-2">
          {context.levels.map((level) => (
            <li key={level.level}>
              <label
                className={`rounded-section flex min-h-11 cursor-pointer flex-wrap items-center gap-x-3 gap-y-1 border px-3 py-2 text-[13px] ${
                  value === level.level ? 'border-link bg-info-bg' : 'border-line-strong bg-high'
                } ${level.allowed ? '' : 'opacity-60'}`}
              >
                <input
                  type="radio"
                  name="leverage"
                  value={level.level}
                  checked={value === level.level}
                  disabled={!level.allowed}
                  onChange={() => onChange(level.level)}
                  className="accent-[var(--color-link)]"
                />
                {/* Variant C puts a word first; the words themselves wait on
                    the A/B test, so the level stays visible behind it. */}
                <span className="font-medium">
                  {variant === 'C' ? riskWord(level.level) : `${level.level}x`}
                </span>
                <span className="text-fg-2">
                  holds <MoneyText paise={level.marginPaise} whole />
                </span>
                <span className="text-fg-3 ml-auto">
                  forced close {level.forcedCloseDistancePct} away
                </span>
                {level.allowed ? null : <span className="text-amber w-full">{level.reason}</span>}
                {/* No level is labelled a pick or a recommendation (PRD): the
                    chosen level is simply the one that is checked. */}
              </label>
            </li>
          ))}
        </ul>
      </fieldset>

      {variant === 'A' ? (
        <p className="text-fg-2 mt-3 text-[13px]">
          You are putting <MoneyText paise={capitalPaise ?? '0'} whole /> in and accepting a loss of{' '}
          <MoneyText paise={maxLossPaise} whole /> if the stop fills at its price.
        </p>
      ) : null}

      {variant === 'B' ? (
        context.odds === null ? (
          <p className="text-fg-3 mt-3 text-[13px]">{context.oddsNote}</p>
        ) : (
          <p className="text-fg-2 mt-3 text-[13px]">
            A stop this far away was reached in {context.odds.hits} of {context.odds.windows}{' '}
            windows, counted on {context.odds.source}. Counts, not a forecast.
          </p>
        )
      ) : null}

      {variant === 'fallback' ? (
        <p className="text-fg-3 mt-3 text-xs">
          Each level shows what the account holds and how far a forced close sits. Your stop and the
          most you can lose are the same at every level.
        </p>
      ) : null}
    </section>
  );
}

/**
 * Variant C maps three words onto the levels (1x, 2x-3x, 4x-5x). The words are
 * placeholders on purpose: spec 04 says they are named after the test, and
 * inventing them now is how an untested default becomes the product.
 */
function riskWord(level: number): string {
  if (level <= 1) return `${level}x · steadiest`;
  if (level <= 3) return `${level}x · middle`;
  return `${level}x · sharpest`;
}
