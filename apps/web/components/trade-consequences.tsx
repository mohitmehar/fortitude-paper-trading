import { describeCostToHold, MoneyText } from '@fortitude/ui';

import { withExplainers } from './explain-term';
import { lossNote } from './loss-note';
import { blockSentence } from '../lib/block-sentence';
import type { PreviewResponse } from '../lib/contracts';

/**
 * The consequences of a draft, in the design's order (T1): the most he can
 * lose, the gap line when the card has one, what he could make and the cost to
 * hold side by side, why, and the safety line. Every figure is the engine's,
 * from the preview; while a rebuild is in flight the old figures stay, greyed.
 *
 * A draft the app is blocking is not dressed as a trade: the hero says why in
 * one sentence (with his limit in rupees when it is the per-trade limit), and
 * the profit tile, the Why line and the green safety tick are left out, so
 * nothing on screen promises something that cannot be placed.
 *
 * Shared by the ticket's preview and the chart's side card, so a draft reads
 * the same wherever it is built. The placeable card itself is `TradeCard`.
 */
export function TradeConsequences({
  preview,
  pending = false,
  compact = false,
}: {
  preview: PreviewResponse;
  pending?: boolean;
  /** The chart's narrow side card: the hero a size down. */
  compact?: boolean;
}) {
  const figures = {
    fundingPerDayPaise: preview.fundingPerDayPaise,
    marginPaise: preview.marginPaise,
    maxLossPaise: preview.maxLossPaise,
  };
  const blocked = !preview.allowed;

  if (blocked) {
    const overLimit = preview.checks.some((c) => c.id === 2 && !c.passed);
    return (
      <div
        className={`flex flex-col gap-2.5 transition-opacity ${pending ? 'opacity-60' : ''}`}
        aria-busy={pending}
      >
        <div
          role="alert"
          className="rounded-kisa bg-risk-band px-4 py-3.5"
          data-testid="cannot-place"
        >
          <p className="text-down text-xs font-semibold uppercase tracking-[0.06em]">
            {overLimit ? 'Over your limit' : 'Cannot be placed as it is'}
          </p>
          <p className="text-down mt-1 text-[15px] font-medium leading-snug">
            {blockSentence(preview) ?? 'The risk checks did not pass.'}
          </p>
          <p className="text-fg-2 mt-1 text-xs leading-snug">
            Change the trade and it is checked again.
          </p>
        </div>
      </div>
    );
  }

  const lose = (
    <div className="rounded-kisa bg-risk-band px-4 py-3.5" data-testid="most-you-can-lose">
      <p className="text-down text-xs font-semibold uppercase tracking-[0.06em]">
        Most you can lose on this trade
      </p>
      <p className="text-risk">
        {compact ? (
          <span className="money text-[28px] leading-tight">
            <MoneyText paise={preview.maxLossPaise} whole round="up" />
          </span>
        ) : (
          <MoneyText paise={preview.maxLossPaise} whole round="up" size="xl" />
        )}
      </p>
      <p className="text-fg-2 mt-1 text-xs leading-snug">
        {lossNote(preview, (text) => withExplainers(text, figures))}
        {preview.nearestSize ? ', at the nearest size we can trade' : ''}
        {compact ? '' : ' · paper money'}
      </p>
    </div>
  );
  const make = (
    <div className="rounded-kisa bg-protected-bg px-4 py-3.5">
      <p className="text-up text-xs font-semibold uppercase tracking-[0.06em]">
        {compact ? 'If it works' : 'Could make'}
      </p>
      <p className={`text-gain money leading-tight ${compact ? 'text-[28px]' : 'text-[22px]'}`}>
        {compact ? '+' : null}
        <MoneyText paise={preview.targetGainPaise} whole round="down" />
      </p>
      <p className="text-fg-2 text-xs">at your target</p>
    </div>
  );
  const hold = (
    <div className="rounded-kisa bg-high px-4 py-3">
      <p className="text-fg-2 text-xs font-semibold uppercase tracking-[0.06em]">Cost to hold</p>
      <p className="text-fg money text-[17px] leading-snug">
        {describeCostToHold(preview.fundingPerDayPaise)}
      </p>
      <p className="text-fg-2 text-xs">{withExplainers('funding, from live rates', figures)}</p>
    </div>
  );
  // The api's margin figure, one quiet line: what the trade ties up, which a
  // trader sizing a risk wants to know before he reviews it.
  const held = (
    <p
      data-testid="margin-required"
      className="text-fg-2 flex items-baseline justify-between gap-3 px-1 text-[13px]"
    >
      <span>Set aside as margin while it is open</span>
      <b className="text-fg">
        <MoneyText paise={preview.marginPaise} whole round="up" />
      </b>
    </p>
  );
  const gap =
    preview.gapWarning === undefined ? null : (
      <p className="rounded-kisa bg-high text-fg-2 flex items-start gap-2.5 px-4 py-3 text-[13px] leading-snug">
        <svg
          width="18"
          height="18"
          viewBox="0 0 24 24"
          aria-hidden="true"
          className="text-fg-3 mt-px shrink-0"
        >
          <circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" strokeWidth="2" />
          <path
            d="M12 7v5l3 2"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
          />
        </svg>
        <span>{preview.gapWarning}</span>
      </p>
    );

  return (
    <div
      className={`flex flex-col gap-2.5 transition-opacity ${pending ? 'opacity-60' : ''}`}
      aria-busy={pending}
    >
      {compact ? (
        <>
          <div className="grid grid-cols-2 gap-2.5">
            {lose}
            {make}
          </div>
          {gap}
          <dl className="text-[13px]">
            <div className="border-line flex items-baseline justify-between gap-3 border-b py-2">
              <dt className="text-fg-3">Cost to hold</dt>
              <dd className="text-fg m-0 font-semibold">
                {describeCostToHold(preview.fundingPerDayPaise)}{' '}
                <span className="text-fg-3 font-normal">{withExplainers('funding', figures)}</span>
              </dd>
            </div>
          </dl>
          {held}
        </>
      ) : (
        <>
          {lose}
          {gap}
          <div className="grid grid-cols-2 gap-2.5">
            {make}
            {hold}
          </div>
          {held}
        </>
      )}

      <p className="text-fg-2 text-[14px] leading-snug">
        <b className="text-fg">Why:</b> {preview.why}
      </p>

      <p className="rounded-kisa bg-protected-bg text-fg flex items-start gap-2.5 px-4 py-3 text-[13px] leading-snug">
        <span
          aria-hidden="true"
          className="bg-gain mt-px inline-flex size-5 shrink-0 items-center justify-center rounded-full text-[11px] font-bold text-white"
        >
          ✓
        </span>
        <span>{withExplainers(preview.safetyLine, figures)}</span>
      </p>
    </div>
  );
}
