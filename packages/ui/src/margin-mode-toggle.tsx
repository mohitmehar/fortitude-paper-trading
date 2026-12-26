import type { ReactNode } from 'react';

import { cn } from './cn';
import { MoneyText } from './money-text';
import type { PaiseInput } from './money';

export type MarginMode = 'isolated' | 'cross';

/** One option, worded and measured by the server. Nothing here is computed. */
export interface MarginModeChoice {
  mode: MarginMode;
  /** "Isolated" / "Cross" */
  title: string;
  /** What actually differs, in words a beginner can read. */
  summary: string;
  /** How far from entry the forced close sits, as a percentage string. */
  forcedClosePct: string;
  /** The most a forced close could take. Integer paise, rounded UP when shown. */
  forcedCloseCanCostPaise: PaiseInput;
}

export interface MarginModeToggleProps {
  value: MarginMode;
  choices: readonly MarginModeChoice[];
  /** The line saying the stop, the rupees at risk and the odds do not change. */
  sameInBoth: string;
  /** Which way the forced close lies, for the sentence: below entry or above. */
  direction: 'below' | 'above';
  onChange: (mode: MarginMode) => void;
  /** True while the card is being rebuilt for the new choice. */
  pending?: boolean;
  className?: string;
  /** The legend; a node when the words "margin mode" are explained on tap. */
  legend?: ReactNode;
}

/**
 * Margin mode, per trade: two native radios, so arrow keys, focus and screen
 * readers work with no extra code.
 *
 * It leads with what does NOT change, because the temptation is to read "cross"
 * as "safer". Then, per option, the two things that do differ: how far away the
 * forced close sits, and the rupees it could take. The longer the distance, the
 * more rupees stand behind it, and the figure says so.
 *
 * Isolated is the default and is listed first. Colour is never the only
 * carrier: the chosen option also has a filled radio and a bold title.
 */
export function MarginModeToggle({
  value,
  choices,
  sameInBoth,
  direction,
  onChange,
  pending = false,
  className,
  legend = 'Margin mode',
}: MarginModeToggleProps) {
  return (
    <fieldset
      className={cn('m-0 min-w-0 border-0 p-0', className)}
      aria-busy={pending}
      data-margin-mode={value}
    >
      <legend className="text-fg-3 mb-1 p-0 text-[13px]">{legend}</legend>
      <p className="text-fg-2 mb-2 text-xs leading-snug">{sameInBoth}</p>
      <div className="flex flex-col gap-2">
        {choices.map((choice) => {
          const selected = choice.mode === value;
          return (
            <label
              key={choice.mode}
              className={cn(
                'rounded-section flex min-h-11 cursor-pointer gap-3 border px-3 py-2.5',
                selected ? 'border-link bg-info-bg' : 'border-line-strong bg-high',
              )}
            >
              <input
                type="radio"
                name="margin-mode"
                value={choice.mode}
                checked={selected}
                onChange={() => onChange(choice.mode)}
                className="accent-link mt-1 size-4 shrink-0"
              />
              <span className="flex min-w-0 flex-col gap-1">
                <span className={cn('text-sm', selected ? 'font-semibold' : 'font-medium')}>
                  {choice.title}
                </span>
                <span className="text-fg-2 text-xs leading-snug">{choice.summary}</span>
                <span className="text-fg-2 flex flex-wrap items-baseline gap-x-1 text-xs">
                  <span>
                    Forced close{' '}
                    <span className="num text-fg font-medium">{choice.forcedClosePct}%</span>{' '}
                    {direction} entry, and could take up to
                  </span>
                  <MoneyText
                    paise={choice.forcedCloseCanCostPaise}
                    whole
                    round="up"
                    tone="down"
                    className="text-xs font-medium"
                  />
                </span>
              </span>
            </label>
          );
        })}
      </div>
    </fieldset>
  );
}
