'use client';

import Link from 'next/link';
import { useEffect, useId, useRef, useState } from 'react';

import { Callout, formatRupees, MoneyText } from '@fortitude/ui';

import { BrowserApiError, fetchSized } from '@/lib/api/browser';
import {
  TARGET_MULTIPLES,
  type PastDays,
  type Side,
  type SizedDraft,
  type SizedResponse,
  type TargetMultiple,
} from '@/lib/contracts';
import { MAX_LEVERAGE } from '@/lib/instruments';

/**
 * Option A (`docs/design/kisa/trade-options.html`): one toggle, one slider.
 *
 * The stop he set at sign-up is used on every trade and never typed here. He
 * chooses leverage or capital; the other stays at its default. The engine
 * (`POST /api/v1/cards/sized`) places the stop where his stop amount is lost
 * on capital x leverage, puts the target 1.5x, 2x or 3x that distance away,
 * builds and checks the card, and counts how often the last 90 days reached
 * each. **The browser works out no figure**: every rupee, price, percentage
 * and count below came back from the server. The only arithmetic here is
 * where to draw a line across the page.
 *
 * Used by Simple trade, the chart's order panel and Chat trade's card, so the
 * three show the same thing in the same words.
 */

export type SizingMode = 'leverage' | 'capital';

const ASK_AFTER_MS = 300;

export interface SizedTrade {
  sized: SizedResponse | null;
  pending: boolean;
  failed: string | null;
  mode: SizingMode;
  setMode: (mode: SizingMode) => void;
  /** The leverage on the slider (in "Choose leverage") or held (in "Choose capital"). */
  leverage: number | null;
  setLeverage: (level: number) => void;
  capitalPaise: string | null;
  setCapitalPaise: (paise: string) => void;
  multiple: TargetMultiple;
  setMultiple: (multiple: TargetMultiple) => void;
}

/**
 * Asks the engine for the trade every time a choice settles. A newer question
 * makes an older answer stale, so a slow reply never overwrites a newer one.
 */
export function useSizedTrade({
  instrument,
  side,
  entry,
  entryRupees,
  enabled = true,
}: {
  instrument: string;
  side: Side;
  /** A limit price in dollars (the chart's entry line). */
  entry?: string;
  /** A limit price he typed in rupees a unit (the ticket, the chat). */
  entryRupees?: string;
  enabled?: boolean;
}): SizedTrade {
  const [mode, setMode] = useState<SizingMode>('leverage');
  const [leverage, setLeverage] = useState<number | null>(null);
  const [capitalPaise, setCapitalPaise] = useState<string | null>(null);
  const [multiple, setMultiple] = useState<TargetMultiple>('2');
  const [sized, setSized] = useState<SizedResponse | null>(null);
  // The question the shown answer was for; a different one is still pending.
  const [answeredFor, setAnsweredFor] = useState<string | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const asked = useRef(0);
  // The defaults the server gave: the held value in each mode.
  const choices = sized?.choices;
  const defaultCapital = choices?.defaultCapitalPaise;
  const defaultLeverage = choices?.defaultLeverage;
  // A different market or side is a different trade: its figures go at once.
  const tradeKey = `${instrument}|${side}`;
  const [shownFor, setShownFor] = useState(tradeKey);
  if (shownFor !== tradeKey) {
    setShownFor(tradeKey);
    setSized(null);
    setFailed(null);
  }

  const draft: SizedDraft = {
    instrument,
    side,
    targetMultiple: multiple,
    ...(mode === 'leverage'
      ? { leverage: leverage ?? defaultLeverage, capitalPaise: defaultCapital }
      : { capitalPaise: capitalPaise ?? undefined, leverage: defaultLeverage }),
    ...(entry !== undefined ? { entry } : {}),
    ...(entryRupees !== undefined ? { entryRupees } : {}),
  };
  const question = JSON.stringify(draft);
  const pending = enabled && answeredFor !== question;

  useEffect(() => {
    if (!enabled) return;
    const mine = (asked.current += 1);
    const timer = setTimeout(() => {
      fetchSized(JSON.parse(question) as SizedDraft)
        .then((data) => {
          if (mine !== asked.current) return;
          setSized(data);
          setFailed(null);
          setAnsweredFor(question);
        })
        .catch((error: unknown) => {
          if (mine !== asked.current) return;
          setFailed(
            error instanceof BrowserApiError && error.detail !== undefined && error.detail !== ''
              ? error.detail
              : 'This could not be priced just now. Try again in a moment.',
          );
          setAnsweredFor(question);
        });
    }, ASK_AFTER_MS);
    return () => clearTimeout(timer);
  }, [enabled, question]);

  return {
    sized: sized !== null && shownFor === tradeKey ? sized : null,
    pending,
    failed,
    mode,
    setMode,
    leverage,
    setLeverage,
    capitalPaise,
    setCapitalPaise,
    multiple,
    setMultiple,
  };
}

// --- the controls ---------------------------------------------------------------------

const SEG =
  'flex min-h-11 flex-1 cursor-pointer items-center justify-center rounded-full px-3 text-[13.5px] font-semibold text-fg-2 has-checked:bg-fg has-checked:text-white has-focus-visible:outline-2 has-focus-visible:outline-link';
const PILL =
  'inline-flex min-h-11 cursor-pointer items-center rounded-full border border-line-faint bg-surface px-3 text-[13px] text-fg-2 has-checked:border-up has-checked:bg-protected-bg has-checked:font-semibold has-checked:text-up has-focus-visible:outline-2 has-focus-visible:outline-link';

/** The target pills, the leverage-or-capital toggle and the one slider. */
export function SizingControls({ trade }: { trade: SizedTrade }) {
  const name = useId();
  const sliderId = useId();
  const { sized, mode } = trade;
  const choices = sized?.choices;
  const shownLeverage = trade.leverage ?? sized?.leverage ?? null;
  const shownCapital = trade.capitalPaise ?? sized?.capitalPaise ?? null;

  return (
    <div className="flex flex-col gap-3.5">
      <fieldset className="flex flex-wrap items-center gap-1.5">
        <legend className="text-fg-2 mb-1.5 text-[13px] font-medium">Target</legend>
        {TARGET_MULTIPLES.map((m) => (
          <label key={m} className={PILL}>
            <input
              type="radio"
              name={`${name}-target`}
              value={m}
              checked={trade.multiple === m}
              onChange={() => trade.setMultiple(m)}
              className="sr-only"
            />
            {m}× stop
          </label>
        ))}
      </fieldset>

      <fieldset className="bg-paper-2 flex rounded-full p-[3px]">
        <legend className="sr-only">What you choose</legend>
        <label className={SEG}>
          <input
            type="radio"
            name={`${name}-mode`}
            value="leverage"
            checked={mode === 'leverage'}
            onChange={() => trade.setMode('leverage')}
            className="sr-only"
          />
          Choose leverage
        </label>
        <label className={SEG}>
          <input
            type="radio"
            name={`${name}-mode`}
            value="capital"
            checked={mode === 'capital'}
            onChange={() => trade.setMode('capital')}
            className="sr-only"
          />
          Choose capital
        </label>
      </fieldset>

      {mode === 'leverage' ? (
        <div>
          <div className="text-fg-2 mb-1.5 flex justify-between text-[13px]">
            <label htmlFor={sliderId}>Leverage</label>
            <b className="num text-fg text-[15px]">
              {shownLeverage === null ? '…' : `${shownLeverage}x`}
            </b>
          </div>
          <input
            id={sliderId}
            type="range"
            min={1}
            max={MAX_LEVERAGE}
            step={1}
            value={shownLeverage ?? 2}
            disabled={shownLeverage === null}
            onChange={(e) => trade.setLeverage(Number(e.target.value))}
            aria-valuetext={shownLeverage === null ? undefined : `${shownLeverage}x`}
            className="accent-go w-full"
          />
          <div className="text-fg-3 flex justify-between text-[11.5px]" aria-hidden="true">
            {[1, 2, 3, 4, 5].map((n) => (
              <span key={n}>{n}x</span>
            ))}
          </div>
          <p className="text-fg-3 mt-2 text-[12.5px]">
            Capital stays at{' '}
            <b className="text-fg-2">
              {choices === undefined ? (
                '…'
              ) : (
                <MoneyText paise={choices.defaultCapitalPaise} whole />
              )}
            </b>
            . You can&rsquo;t go above {MAX_LEVERAGE}x.
          </p>
        </div>
      ) : (
        <div>
          <div className="text-fg-2 mb-1.5 flex justify-between text-[13px]">
            <label htmlFor={sliderId}>Capital</label>
            <b className="num text-fg text-[15px]">
              {shownCapital === null ? '…' : <MoneyText paise={shownCapital} whole />}
            </b>
          </div>
          <input
            id={sliderId}
            type="range"
            min={choices === undefined ? 0 : Number(choices.capitalMinPaise)}
            max={choices === undefined ? 0 : Number(choices.capitalMaxPaise)}
            step={choices === undefined ? 1 : Number(choices.capitalStepPaise)}
            value={shownCapital === null ? 0 : Number(shownCapital)}
            disabled={choices === undefined}
            onChange={(e) => trade.setCapitalPaise(String(Math.trunc(Number(e.target.value))))}
            aria-valuetext={
              shownCapital === null ? undefined : formatRupees(shownCapital, { whole: true })
            }
            className="accent-go w-full"
          />
          {choices === undefined ? null : (
            <div className="text-fg-3 flex justify-between text-[11.5px]" aria-hidden="true">
              <MoneyText paise={choices.capitalMinPaise} whole />
              <MoneyText paise={choices.capitalMaxPaise} whole />
            </div>
          )}
          <p className="text-fg-3 mt-2 text-[12.5px]">
            Leverage stays at{' '}
            <b className="text-fg-2">
              {choices === undefined ? '…' : `${choices.defaultLeverage}x`}
            </b>
            . Never more than your free money.
          </p>
        </div>
      )}
    </div>
  );
}

// --- the result -----------------------------------------------------------------------

/** "1.2500" as "1.25". A percentage the engine sent, shown to two places. */
function pct(value: string): string {
  return Number(value).toFixed(2);
}

function countWords(days: PastDays | null, verb: 'hit' | 'reached'): string {
  if (days === null) return '';
  return days.kind === 'known' ? `${verb} ${days.count}/${days.days}` : 'not enough history';
}

/**
 * Lose at the stop and make at the target, the engine's figures after fees,
 * with the stop amount's source one tap away.
 */
export function StopAndTarget({ sized, pending }: { sized: SizedResponse; pending: boolean }) {
  const p = sized.preview;
  return (
    <section
      aria-label="Lose at the stop, make at the target"
      className={`rounded-section border-line-strong grid grid-cols-2 overflow-hidden border ${pending ? 'opacity-60' : ''}`}
    >
      <div className="bg-risk-band px-3.5 py-3">
        <p className="text-fg-2 text-xs">Lose at the stop</p>
        <p className="num text-down text-[27px] font-bold leading-tight tracking-tight">
          −<MoneyText paise={p.maxLossPaise} whole round="up" />
        </p>
        <p className="text-fg-3 text-[11.5px]">
          your per-trade limit ·{' '}
          <Link href="/limits" className="text-link hover:text-link-hover font-medium">
            change in Limits
          </Link>
        </p>
      </div>
      <div className="bg-protected-bg px-3.5 py-3 text-right">
        <p className="text-fg-2 text-xs">Make at the target</p>
        <p className="num text-up text-[27px] font-bold leading-tight tracking-tight">
          +<MoneyText paise={p.targetGainPaise} whole round="down" />
        </p>
        <p className="text-fg-3 text-[11.5px]">{sized.targetMultiple}× the stop distance</p>
      </div>
      <p className="bg-raised border-line text-fg-3 col-span-2 flex flex-wrap justify-between gap-x-3 border-t px-3.5 py-1.5 text-[11.5px]">
        <span>
          After fees
          {p.feesWithGstPaise === undefined ? null : (
            <>
              {' '}
              (about <MoneyText paise={p.feesWithGstPaise} whole round="up" />)
            </>
          )}
        </span>
        <span className="num">
          <b className="text-down">
            −<MoneyText paise={p.maxLossPaise} whole round="up" />
          </b>{' '}
          ·{' '}
          <b className="text-up">
            +<MoneyText paise={p.targetGainPaise} whole round="down" />
          </b>
        </span>
      </p>
    </section>
  );
}

/** Stop, entry and target on one line, drawn to scale, each with its count. */
export function PriceLine({ sized }: { sized: SizedResponse }) {
  const p = sized.preview;
  const stop = Number(p.stopPaise);
  const entry = Number(p.entryPaise);
  const target = p.targetPaise === undefined ? null : Number(p.targetPaise);
  const lo = Math.min(stop, target ?? entry, entry);
  const hi = Math.max(stop, target ?? entry, entry);
  const W = 320;
  const pad = 52;
  // Page geometry only: where each price sits across the drawing.
  const x = (v: number) => (hi === lo ? W / 2 : pad + ((v - lo) / (hi - lo)) * (W - 2 * pad));
  const xs = x(stop);
  const xe = x(entry);
  const xt = target === null ? null : x(target);
  const label = `Stop ${pct(sized.stopPct)}% away, ${countWords(sized.stopHit, 'hit')}${
    sized.targetPct === undefined
      ? ''
      : `; target ${pct(sized.targetPct)}% away, ${countWords(sized.targetReached, 'reached')}`
  }`;
  return (
    <figure aria-label="Where the stop and target sit" className="my-1">
      <svg
        viewBox={`0 0 ${W} 90`}
        role="img"
        aria-label={label}
        className="block h-[90px] w-full overflow-visible"
      >
        <rect
          x={Math.min(xs, xe)}
          y={36}
          width={Math.abs(xe - xs)}
          height={14}
          rx={4}
          fill="var(--color-risk)"
          opacity={0.85}
        />
        {xt === null ? null : (
          <rect
            x={Math.min(xe, xt)}
            y={36}
            width={Math.abs(xt - xe)}
            height={14}
            rx={4}
            fill="var(--color-gain)"
            opacity={0.85}
          />
        )}
        <line x1={xe} x2={xe} y1={28} y2={58} stroke="var(--color-fg)" strokeWidth={2} />
        <text
          x={xe}
          y={20}
          textAnchor="middle"
          fontSize={11}
          fontWeight={700}
          fill="var(--color-fg)"
        >
          Entry {rupeeText(p.entryPaise)}
        </text>
        <text
          x={xs}
          y={72}
          textAnchor="middle"
          fontSize={11}
          fontWeight={700}
          fill="var(--color-down)"
        >
          Stop {rupeeText(p.stopPaise)}
        </text>
        <text x={xs} y={86} textAnchor="middle" fontSize={10} fill="var(--color-fg-3)">
          {pct(sized.stopPct)}% · {countWords(sized.stopHit, 'hit')}
        </text>
        {xt === null || p.targetPaise === undefined || sized.targetPct === undefined ? null : (
          <>
            <text
              x={xt}
              y={72}
              textAnchor="middle"
              fontSize={11}
              fontWeight={700}
              fill="var(--color-up)"
            >
              Target {rupeeText(p.targetPaise)}
            </text>
            <text x={xt} y={86} textAnchor="middle" fontSize={10} fill="var(--color-fg-3)">
              {pct(sized.targetPct)}% · {countWords(sized.targetReached, 'reached')}
            </text>
          </>
        )}
      </svg>
      <figcaption className="sr-only">{label}</figcaption>
    </figure>
  );
}

/** Whole rupees a unit, as text for the drawing (MoneyText is HTML, not SVG). */
function rupeeText(paise: string): string {
  return formatRupees(paise, { whole: true });
}

/** Capital, leverage and position: what he chose, as the engine used it. */
export function SizeRows({ sized }: { sized: SizedResponse }) {
  return (
    <dl className="grid grid-cols-[1fr_auto] gap-y-1 text-sm">
      <dt className="text-fg-2">Capital</dt>
      <dd className="num text-right font-semibold">
        <MoneyText paise={sized.capitalPaise} whole />
      </dd>
      <dt className="text-fg-2">Leverage</dt>
      <dd className="num text-right font-semibold">{sized.leverage}x</dd>
      <dt className="text-fg-2">Position</dt>
      <dd className="num text-right font-semibold">
        <MoneyText paise={sized.positionPaise} whole />
      </dd>
      <dt className="text-fg-2">Of yours held</dt>
      <dd className="num text-right font-semibold">
        <MoneyText paise={sized.preview.marginPaise} whole />
      </dd>
      <dt className="text-fg-2">Cost to hold</dt>
      <dd className="num text-right font-semibold">
        <MoneyText paise={sized.preview.fundingPerDayPaise} whole /> a day
      </dd>
    </dl>
  );
}

/** "Hit on about N of the last 90 days", with one dot a day. Past days, not a forecast. */
export function StopOddsStrip({ sized, name }: { sized: SizedResponse; name: string }) {
  const hit = sized.stopHit;
  if (hit.kind === 'not_enough_history') {
    return (
      <section
        aria-label="How often a stop this close was hit"
        className="bg-bg rounded-section px-3.5 py-3"
      >
        <p className="text-[15px] font-bold">Not enough history to count yet</p>
        <p className="text-fg-3 mt-1 text-[11.5px] leading-snug">
          {hit.message} We have {hit.daysFound} of the {hit.days} days needed, so there is no count
          rather than a guess.
        </p>
      </section>
    );
  }
  const tone = hit.count <= 8 ? 'text-up' : hit.count <= 22 ? 'text-amber' : 'text-down';
  return (
    <section
      aria-label="How often a stop this close was hit"
      className="bg-bg rounded-section px-3.5 py-3"
    >
      <p className={`text-[15px] font-bold ${tone}`}>
        Hit on about {hit.count} of the last {hit.days} days
      </p>
      <div
        className="my-2.5 grid grid-cols-[repeat(30,minmax(0,1fr))] gap-[2.5px]"
        aria-hidden="true"
      >
        {Array.from({ length: hit.days }, (_, i) => (
          <i
            key={i}
            className={`aspect-square rounded-full ${i < hit.count ? 'bg-risk' : 'bg-line-faint'}`}
          />
        ))}
      </div>
      <p className="text-fg-3 text-[11.5px] leading-snug">
        Days {name.toLowerCase()} moved that far against you within the day. Past days, not a
        forecast.
      </p>
    </section>
  );
}

/** Everything under the controls: the line, the rows, the odds, and any block. */
export function SizedResult({ trade, name }: { trade: SizedTrade; name: string }) {
  const { sized, pending, failed } = trade;
  if (sized === null) {
    return failed !== null ? (
      <Callout tone="warning">{failed}</Callout>
    ) : (
      <p role="status" className="text-fg-3 text-sm">
        Working out your figures…
      </p>
    );
  }
  return (
    <div className={`flex flex-col gap-3 ${pending ? 'opacity-70' : ''}`}>
      {failed === null ? null : <Callout tone="warning">{failed}</Callout>}
      <PriceLine sized={sized} />
      <SizeRows sized={sized} />
      <StopOddsStrip sized={sized} name={name} />
      {sized.preview.allowed ? null : (
        <Callout tone="warning">
          {sized.preview.blockReason ?? 'The risk check blocked this trade.'}
        </Callout>
      )}
    </div>
  );
}
