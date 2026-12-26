import type { ReactNode } from 'react';

import { AssetBadge } from '../automate/asset-badge';
import { labelFor } from './readback-labels';
import type { SavedReadback } from '../../lib/wire/rules';

/**
 * S21 section 1, "How I read it" (design `docs/design/kisa/rule.html`): the
 * saved version as one card per case.
 *
 * Every line arrives rendered by the api in code from the stored spec
 * (`fortitude_rules.readback.saved_readback`); the only model-written string
 * is each case's label, and it went through the decoder's scrub. Nothing is
 * amber - a version cannot be saved with an unconfirmed value - so there is no
 * confirm control here. Changing it is the composer below, which makes the
 * next version.
 *
 * The bar picker is shown read-only, as the design draws it: code picks the
 * bars from what the rule needs, never him and never the model (Q25).
 */

const FRAMES = ['daily', 'hourly', '15-minute'] as const;

const FRAME_LABEL: Record<(typeof FRAMES)[number], string> = {
  daily: 'Daily',
  hourly: 'Hourly',
  '15-minute': '15-minute',
};

export function SavedReadbackSection({
  readback,
  heading,
  after,
}: {
  readback: SavedReadback;
  heading: ReactNode;
  after?: ReactNode;
}) {
  return (
    <section id="readback" aria-label="How I read it" className="scroll-mt-24">
      {heading}

      <div className="mb-4 flex flex-wrap items-center gap-x-3 gap-y-2">
        <span className="text-fg-3 text-xs font-semibold uppercase tracking-[0.06em]">
          Checks prices on
        </span>
        <span
          role="group"
          aria-label="Bars it decides on, picked by Fortitude"
          className="bg-hover inline-flex rounded-full p-1"
        >
          {FRAMES.map((frame) => (
            <span
              key={frame}
              aria-current={readback.timeframe === frame ? 'true' : undefined}
              className={`rounded-full px-3.5 py-1 text-[13px] ${
                readback.timeframe === frame
                  ? 'bg-raised text-fg font-semibold shadow-sm'
                  : 'text-fg-3'
              }`}
            >
              {FRAME_LABEL[frame]}
            </span>
          ))}
        </span>
        <span className="text-fg-2 text-[13px]">
          Picked by Fortitude from what your rule needs.
        </span>
      </div>

      <ol className="grid gap-4 lg:grid-cols-2">
        {readback.cases.map((c, i) => (
          <li key={c.caseId}>
            <article
              aria-label={`Case ${i + 1}: ${c.label}`}
              className="panel flex h-full flex-col p-4 sm:p-5"
            >
              <div className="mb-2 flex items-center gap-3">
                <AssetBadge instrument={readback.instrument} className="size-[34px]" />
                <div className="min-w-0">
                  <p className="text-fg-3 num text-[11px] font-semibold uppercase tracking-[0.08em]">
                    Case {i + 1}
                  </p>
                  <h3 className="font-display text-lg font-semibold leading-tight">{c.label}</h3>
                </div>
              </div>
              <dl className="m-0">
                {c.lines.map((line) => (
                  <div
                    key={line.valueRef}
                    className="border-line grid grid-cols-[76px_1fr] gap-3 border-t py-2.5 text-sm"
                  >
                    <dt className="text-fg-3 pt-0.5 text-[11px] font-semibold uppercase tracking-[0.06em]">
                      {labelFor(line)}
                    </dt>
                    <dd className="m-0">{line.text}</dd>
                  </div>
                ))}
              </dl>
            </article>
          </li>
        ))}
      </ol>

      {readback.notes.length + readback.footer.length === 0 ? null : (
        <ul className="text-fg-3 mt-3 flex flex-col gap-1 text-[13px]">
          {[...readback.notes, ...readback.footer].map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      )}

      {after === undefined ? null : <div className="mt-4">{after}</div>}
    </section>
  );
}
