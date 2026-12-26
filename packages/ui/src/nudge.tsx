'use client';

import type { ReactNode } from 'react';

import { cn } from './cn';
import { KisaFace } from './kisa-face';

/**
 * An AI nudge against a costly habit (T12), shown above the slide on the card
 * and in the chart's trade panel. Drawn as the design's `.nudge.warn`: Kisa's
 * face beside the sentence, attached to the thing it is about.
 *
 * Three things this component guarantees, because they are rules rather than
 * styling:
 *
 * 1. **Nothing here blocks.** The three actions are soft, and the slide stays
 *    live beside them. Hard limits are the risk engine's job, not a nudge's.
 * 2. **Every word comes from the server.** Code supplies the sentence and the
 *    cost line; the model only words the sentence, and fixed wording is used
 *    when it fails, is slow, or returns a number code did not supply.
 * 3. **No direction, no price, no target.** This component has no slot for one.
 *    The words themselves are checked on the server, against the list in
 *    `apps/web/lib/fixtures/nudges.ts`, because that is where the sentence is
 *    chosen; nothing a screen can pass in here can reinstate one.
 */

export type NudgeAction = 'go_ahead' | 'wait_30' | 'cancel';

export interface NudgeProps {
  /** One sentence, from the server. */
  text: string;
  /**
   * The cost from his own trades: "2 of 6 won, against 9 of 15 otherwise".
   * The server omits it below 5 trades with the pattern, and when the pattern
   * trades did better than his others. A node, not a string, so any rupee
   * figure inside it arrives as a `<MoneyText/>` over integer paise.
   */
  costLine?: ReactNode;
  /**
   * Why this nudge fired, one short line each, from the server ("Third trade
   * in 20 minutes"). Optional; nothing is shown when absent.
   */
  reasons?: readonly string[];
  /** `fixed` wording is shown when the model failed; it says so quietly. */
  source?: 'ai' | 'fixed';
  onAction?: (action: NudgeAction) => void;
  /**
   * "Fewer tips like this". Shown only when a handler is passed, so callers
   * that have nowhere to record the preference are unaffected.
   */
  onFewer?: () => void;
  className?: string;
}

const ACTIONS: { id: NudgeAction; label: string; primary?: boolean }[] = [
  { id: 'go_ahead', label: 'Go ahead' },
  { id: 'wait_30', label: 'Wait 30 minutes', primary: true },
  { id: 'cancel', label: 'Cancel' },
];

export function Nudge({
  text,
  costLine,
  reasons,
  source = 'fixed',
  onAction,
  onFewer,
  className,
}: NudgeProps) {
  return (
    <section
      aria-label="A note on this trade"
      className={cn(
        'rounded-kisa border-warn-line bg-raised animate-rise flex items-start gap-3 border bg-[linear-gradient(180deg,#fff,#fffaf0)] px-3.5 py-3 text-sm shadow-[0_6px_20px_rgba(201,138,18,0.1)]',
        className,
      )}
    >
      <KisaFace size={28} mood="oh" className="mt-0.5 shrink-0" />
      <div className="min-w-0 flex-1">
        <p className="text-fg font-medium leading-snug">{text}</p>
        {costLine === undefined || costLine === null ? null : (
          <p className="text-fg-2 mt-1 text-[13px] leading-snug">
            From your own trades: {costLine}
          </p>
        )}
        {reasons && reasons.length > 0 ? (
          <ul aria-label="Why Kisa says this" className="text-fg-2 mt-1.5 text-[13px] leading-snug">
            {reasons.map((r) => (
              <li key={r} className="flex gap-1.5">
                <span aria-hidden="true">·</span>
                {r}
              </li>
            ))}
          </ul>
        ) : null}
        <div className="mt-2.5 flex flex-wrap gap-2">
          {ACTIONS.map((action) => (
            <button
              key={action.id}
              type="button"
              onClick={() => onAction?.(action.id)}
              className={cn(
                'inline-flex min-h-11 items-center rounded-full px-3.5 text-[13px] font-semibold',
                action.primary ? 'bg-fg text-white' : 'bg-hover text-fg-2 hover:text-fg',
              )}
            >
              {action.label}
            </button>
          ))}
        </div>
        <div className="mt-1.5 flex flex-wrap items-center gap-x-3">
          {source === 'fixed' ? <p className="text-fg-3 text-xs">Standard wording.</p> : null}
          {onFewer ? (
            <button
              type="button"
              onClick={onFewer}
              className="text-fg-3 hover:text-fg-2 inline-flex min-h-11 items-center text-xs underline-offset-2 hover:underline"
            >
              Fewer tips like this
            </button>
          ) : null}
        </div>
      </div>
    </section>
  );
}
