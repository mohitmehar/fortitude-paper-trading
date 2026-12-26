'use client';

import type { ReactNode } from 'react';

import { KisaFace, ShowMeAround, useFirstVisitTour, type KisaTourStep } from '../kisa';

/**
 * The design's page head for positions, alerts and why (`.head` / `.page-h`):
 * a small label, the h1, a lead line, and on the right the tags and "Show me
 * around". The screen's tour is registered here so the chip and Kisa's orb can
 * run it again; it starts by itself once per browser.
 *
 * Tour steps point at selectors on the page and say only what is drawn there.
 */
export function ScreenHead({
  label,
  title,
  lead,
  tags,
  tourKey,
  tour,
  face = false,
}: {
  label: string;
  title: string;
  lead?: ReactNode;
  tags?: ReactNode;
  tourKey?: string;
  tour?: readonly KisaTourStep[];
  face?: boolean;
}) {
  return (
    <div className="mb-5 mt-1 flex flex-wrap items-end justify-between gap-4">
      <div className="flex items-center gap-3.5">
        {face ? <KisaFace size={52} className="hidden shrink-0 sm:inline-flex" /> : null}
        <div>
          <p className="text-fg-3 text-xs font-semibold uppercase tracking-[0.08em]">{label}</p>
          <h1 className="text-[28px] font-bold leading-[1.1] sm:text-[34px]">{title}</h1>
          {lead ? <p className="text-fg-2 mt-1.5 text-[15px]">{lead}</p> : null}
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-2.5">
        {tags}
        {tourKey !== undefined && tour !== undefined ? (
          <Tour tourKey={tourKey} steps={tour} />
        ) : null}
      </div>
    </div>
  );
}

function Tour({ tourKey, steps }: { tourKey: string; steps: readonly KisaTourStep[] }) {
  useFirstVisitTour(tourKey, steps);
  return <ShowMeAround />;
}

/** The design's quiet tag: "In rupees · live prices", "Paper · Not real money". */
export function HeadTag({ children, live = false }: { children: ReactNode; live?: boolean }) {
  return (
    <span className="text-fg-2 inline-flex items-center gap-2 text-[13px]">
      {live ? (
        <span
          aria-hidden="true"
          className="bg-kisa size-2 rounded-full shadow-[0_0_0_3px_var(--color-kisa-soft)]"
        />
      ) : null}
      {children}
    </span>
  );
}
