'use client';

import { Callout, LabelledRow } from '@fortitude/ui';

import { labelFor } from './readback-card';
import type { Unsupported } from '../../lib/wire/rules';

/**
 * "I can't do that yet" (S20, P2).
 *
 * Three things, in this order: what he asked, what cannot be done, and the
 * nearest rule that can — read back the same way, with one button that takes
 * it. When there is no sensible nearest rule, the message stands alone and the
 * card says what the vocabulary does cover.
 *
 * Q25 is the big one this card carries: a weekday, a clock or the US session
 * cannot be expressed at all, and nothing here pretends otherwise. The sentence
 * is the api's own fixed wording, not the model's.
 */

export interface UnsupportedCardProps {
  part: Unsupported;
  supportedSummary: string;
  onUseNearest?: (part: Unsupported) => void;
}

export function UnsupportedCard({ part, supportedSummary, onUseNearest }: UnsupportedCardProps) {
  return (
    <section
      aria-label="I can't do that yet"
      className="rounded-kisa border-warn-line bg-warn-bg border border-dashed p-3.5 sm:p-4"
    >
      <h3 className="text-amber text-base font-semibold">I can&apos;t do that yet</h3>
      <p className="text-fg mt-1 text-sm">{part.message}</p>

      {part.quote === '' ? null : (
        <p className="text-fg-2 mt-3 text-[13px]">
          You asked: <q className="text-fg">{part.quote}</q>
        </p>
      )}

      {part.nearest === null ? (
        <Callout tone="info" className="mt-3">
          {part.nearestLabel ?? supportedSummary}
        </Callout>
      ) : (
        <div className="rounded-section border-line bg-raised mt-3 border p-3.5">
          <p className="text-fg-2 text-[13px]">
            The nearest rule I can write: <span className="text-fg">{part.nearestLabel}</span>
          </p>
          <dl className="m-0 mt-2">
            {part.nearest.lines.map((line) => (
              <LabelledRow key={line.valueRef} label={labelFor(line)}>
                {line.text}
              </LabelledRow>
            ))}
          </dl>
          {onUseNearest === undefined ? null : (
            <button
              type="button"
              onClick={() => onUseNearest(part)}
              className="rounded-control border-line-faint text-fg hover:bg-hover mt-3 min-h-11 border px-4 text-sm"
            >
              Use this instead
            </button>
          )}
        </div>
      )}
    </section>
  );
}
