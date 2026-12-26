import { MoneyText } from '@fortitude/ui';

import type { Paise } from '../../lib/contracts';

// Relative imports rather than the `@/` alias throughout `components/*/`: the
// shared vitest config does not resolve the bundler's alias, and these
// components are rendered in unit tests.

/**
 * The three figures, in the one order they are ever shown: **worst month,
 * deepest fall, then return after fees and funding** (rule 5, PRD principle 5).
 *
 * One component rather than three, in the marketplace row and on the strategy
 * card and on a rule's backtest, so the order is written down once and
 * `apps/web/tests/marketplace.test.tsx` can hold it there. There is no
 * prop that reorders them.
 *
 * Deepest fall arrives as a positive magnitude, the way the lab measures it, so
 * it is labelled rather than signed.
 */

export interface WorstBeforeBestProps {
  worstMonthPaise: Paise;
  deepestFallPaise: Paise;
  returnPaise: Paise;
  /**
   * `row` for a list line; `tile` for a marketplace card, the two losses in one
   * coral band; `card` for three equal boxes (a rule's backtest); `frames` for the headline
   * figures on S18, each loss in its own coral frame. The return is always last, beneath the losses.
   */
  layout?: 'row' | 'tile' | 'card' | 'frames';
}

const LABELS = {
  worst: 'Worst month',
  fall: 'Deepest fall',
  net: 'Return after fees and funding',
} as const;

export function WorstBeforeBest({
  worstMonthPaise,
  deepestFallPaise,
  returnPaise,
  layout = 'row',
}: WorstBeforeBestProps) {
  const ret = (
    <MoneyText
      paise={returnPaise}
      whole
      signed
      tone={returnPaise.startsWith('-') ? 'down' : 'up'}
    />
  );
  if (layout === 'card') {
    return (
      <dl className="grid gap-3 sm:grid-cols-3">
        <div className="rounded-section bg-high px-3.5 py-3">
          <dt className="text-fg-3 text-[13px]">{LABELS.worst}</dt>
          <dd className="mt-0.5 text-lg font-medium">
            <MoneyText paise={worstMonthPaise} whole tone="down" />
          </dd>
        </div>
        <div className="rounded-section bg-high px-3.5 py-3">
          <dt className="text-fg-3 text-[13px]">{LABELS.fall}</dt>
          <dd className="mt-0.5 text-lg font-medium">
            <MoneyText paise={deepestFallPaise} whole tone="down" />
          </dd>
        </div>
        <div className="rounded-section bg-high px-3.5 py-3">
          <dt className="text-fg-3 text-[13px]">{LABELS.net}</dt>
          <dd className="mt-0.5 text-lg font-medium">{ret}</dd>
        </div>
      </dl>
    );
  }
  if (layout === 'row') {
    return (
      <dl className="flex flex-wrap gap-x-6 gap-y-1 text-[13px] sm:flex-nowrap">
        <div>
          <dt className="text-fg-3 text-[13px]">{LABELS.worst}</dt>
          <dd className="m-0">
            <MoneyText paise={worstMonthPaise} whole tone="down" />
          </dd>
        </div>
        <div>
          <dt className="text-fg-3 text-[13px]">{LABELS.fall}</dt>
          <dd className="m-0">
            <MoneyText paise={deepestFallPaise} whole tone="down" />
          </dd>
        </div>
        <div>
          <dt className="text-fg-3 text-[13px]">{LABELS.net}</dt>
          <dd className="m-0">{ret}</dd>
        </div>
      </dl>
    );
  }
  const card = layout === 'frames';
  const frame = card
    ? 'rounded-kisa bg-risk-band px-[18px] py-4'
    : 'bg-risk-band py-3 first:rounded-l-section first:pl-3.5 [&:nth-child(2)]:rounded-r-section [&:nth-child(2)]:pr-3.5';
  const label = 'text-fg-3 text-xs font-semibold uppercase tracking-[0.06em]';
  const figure = card
    ? 'money text-risk m-0 mt-1 text-[30px] leading-tight'
    : 'money text-risk m-0 text-[22px]';
  return (
    <dl className={card ? 'm-0 grid grid-cols-2 gap-2.5' : 'm-0 grid grid-cols-2'}>
      <div className={frame}>
        <dt className={label}>{LABELS.worst}</dt>
        <dd className={figure}>
          <MoneyText paise={worstMonthPaise} whole tone="down" />
        </dd>
      </div>
      <div className={frame}>
        <dt className={label}>{LABELS.fall}</dt>
        <dd className={figure}>
          <MoneyText paise={deepestFallPaise} whole tone="down" />
        </dd>
      </div>
      <div
        className={`col-span-2 flex items-baseline justify-between gap-2.5 ${card ? 'border-line mt-1.5 border-t pt-3' : 'mt-3'}`}
      >
        <dt className="text-fg-2 text-[13px]">Then, what it made after fees and funding</dt>
        <dd className={`money text-fg m-0 ${card ? 'text-[22px]' : 'text-lg'}`}>{ret}</dd>
      </div>
    </dl>
  );
}
