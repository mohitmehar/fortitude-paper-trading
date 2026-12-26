'use client';

import { AmberValue, LabelledRow, Pill } from '@fortitude/ui';

import { labelFor } from './readback-labels';
import type { ReadbackCase } from '../../lib/wire/rules';

/**
 * One read-back card: a rule in his own terms, one line each (S20, P2).
 *
 * Every line is rendered from the validated spec by code. The only string the
 * model writes is the case's label. A value he did not state arrives with
 * `amber: true` and is shown by `<AmberValue/>`, which means the one tap that
 * confirms it; until every one is confirmed, nothing downstream is enabled.
 *
 * There is no prop here that could place an order, and no "run" control: this
 * card is a reading, not an approval.
 */

export { labelFor };

export interface ReadbackCardProps {
  readbackCase: ReadbackCase;
  /** The `valueRef`s he has tapped. */
  confirmed: ReadonlySet<string>;
  onConfirm: (valueRef: string) => void;
  footer?: readonly string[];
  notes?: readonly string[];
}

export function ReadbackCard({
  readbackCase,
  confirmed,
  onConfirm,
  footer = [],
  notes = [],
}: ReadbackCardProps) {
  const amberLeft = readbackCase.lines.filter(
    (line) => line.amber && !confirmed.has(line.valueRef),
  ).length;

  return (
    <section
      aria-label={`Rule: ${readbackCase.label}`}
      className="rounded-kisa border-line-strong bg-raised border p-3.5 sm:p-4"
    >
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <h3 className="text-base font-semibold">{readbackCase.label}</h3>
        {amberLeft > 0 ? (
          <Pill tone="warning">{amberLeft} to confirm</Pill>
        ) : (
          <Pill tone="protected">All confirmed</Pill>
        )}
      </div>

      <dl className="m-0">
        {readbackCase.lines.map((line) => (
          <LabelledRow key={line.valueRef} label={labelFor(line)}>
            {line.amber ? (
              <AmberValue
                label={labelFor(line)}
                confirmed={confirmed.has(line.valueRef)}
                onConfirm={() => onConfirm(line.valueRef)}
              >
                {line.text}
              </AmberValue>
            ) : (
              line.text
            )}
          </LabelledRow>
        ))}
      </dl>

      {notes.map((note) => (
        <p key={note} className="text-fg-2 mt-2 text-[13px]">
          {note}
        </p>
      ))}

      {footer.length === 0 ? null : (
        <ul className="text-fg-3 mt-3 flex flex-col gap-1 text-[13px]">
          {footer.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      )}
    </section>
  );
}
