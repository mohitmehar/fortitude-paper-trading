'use client';

import { useEffect, useRef, useState } from 'react';

import { SwitchOnForm } from './switch-on-form';
import { switchOnPath } from '../../lib/api/browser';
import type { SwitchOnDefaults } from '../../lib/wire/marketplace';

/**
 * Switch-on, folded into the strategy page as the design's sheet (S18 → S19).
 *
 * A native `<dialog>` opened modally, so focus stays inside it, Escape closes
 * it and the page behind is inert: the browser keeps those promises rather
 * than this file. It slides in from the right on a wide screen and up from the
 * bottom on a phone. `/strategies/[slug]/switch-on` still renders the same
 * form on its own page, for a deep link.
 *
 * The slide inside is real: it signs through `POST /v1/strategies/{slug}/switch-on`.
 */
export function SwitchOnSheet({
  defaults,
  strategyName,
}: {
  defaults: SwitchOnDefaults;
  strategyName: string;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    const dialog = ref.current;
    if (dialog === null) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
  }, [open]);

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="rounded-control bg-accent hover:bg-accent-deep shadow-go inline-flex min-h-12 w-full items-center justify-center px-5 text-base font-semibold text-white"
      >
        Switch on
      </button>

      <dialog
        ref={ref}
        aria-labelledby="switch-on-title"
        onClose={() => setOpen(false)}
        onClick={(event) => {
          // A click on the backdrop lands on the dialog itself.
          if (event.target === ref.current) setOpen(false);
        }}
        className="bg-bg shadow-lift text-fg m-0 ml-auto h-dvh max-h-dvh w-full max-w-[480px] overflow-y-auto border-0 p-0 backdrop:bg-[rgba(21,22,26,0.32)] max-sm:mt-auto max-sm:h-auto max-sm:max-h-[92dvh] max-sm:max-w-full max-sm:rounded-t-[24px]"
      >
        <div className="px-5 pb-10 pt-5">
          <div className="flex items-start justify-between gap-3">
            <div>
              <p className="text-fg-3 text-xs font-semibold uppercase tracking-wide">Switch on</p>
              <h2 id="switch-on-title" className="mt-1 text-[22px] font-bold leading-tight">
                {strategyName}
              </h2>
            </div>
            <button
              type="button"
              aria-label="Close"
              onClick={() => setOpen(false)}
              className="bg-paper-2 text-fg-2 hover:text-fg flex size-11 items-center justify-center rounded-full text-xl"
            >
              ×
            </button>
          </div>
          <p className="text-fg-3 mb-5 mt-1 text-[13px]">
            Version <span className="num">{defaults.version}</span>. You can stop it at any time.
          </p>
          {open ? (
            <SwitchOnForm
              defaults={defaults}
              strategyName={strategyName}
              signPath={switchOnPath(defaults.slug)}
            />
          ) : null}
        </div>
      </dialog>
    </>
  );
}
