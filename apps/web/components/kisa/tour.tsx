'use client';

import { useCallback, useEffect, useRef, type ReactNode } from 'react';

import { cn } from '@fortitude/ui';

import { useKisa, type KisaTourStep } from './kisa-provider';

/** The localStorage key that marks a screen's tour as seen. */
export function tourStorageKey(key: string): string {
  return `kisa-tour-${key}`;
}

export interface FirstVisitTourOptions {
  /** Start it on the first visit. Default true; false only registers it. */
  auto?: boolean;
  /** Wait this long after mount, so the screen has drawn. Default 800 ms. */
  delayMs?: number;
}

/**
 * A screen's tour: runs once, the first time this browser opens the screen
 * (stored as `kisa-tour-<key>`), and is registered so the orb and
 * `<ShowMeAround/>` can run it again on request.
 *
 * It never starts under browser automation (`navigator.webdriver`), so an
 * end-to-end test is not covered by a spotlight it did not ask for; a test
 * that wants the tour presses "Show me around".
 */
export function useFirstVisitTour(
  key: string,
  steps: readonly KisaTourStep[],
  { auto = true, delayMs = 800 }: FirstVisitTourOptions = {},
): { run: () => void } {
  const kisa = useKisa();
  const latest = useRef(steps);
  useEffect(() => {
    latest.current = steps;
  }, [steps]);

  const { registerTour, tour } = kisa;
  useEffect(() => registerTour(key, () => latest.current), [key, registerTour]);

  useEffect(() => {
    if (!auto || navigator.webdriver) return;
    const storageKey = tourStorageKey(key);
    try {
      if (window.localStorage.getItem(storageKey) !== null) return;
    } catch {
      return; // Storage blocked: never nag on every visit.
    }
    const timer = window.setTimeout(() => {
      try {
        window.localStorage.setItem(storageKey, new Date().toISOString());
      } catch {
        // Not stored; it simply may show again.
      }
      tour(latest.current);
    }, delayMs);
    return () => window.clearTimeout(timer);
  }, [key, auto, delayMs, tour]);

  const run = useCallback(() => tour(latest.current), [tour]);
  return { run };
}

export interface ShowMeAroundProps {
  /** The tour to run. Defaults to the one the screen registered. */
  steps?: readonly KisaTourStep[];
  label?: string;
  className?: string;
}

/**
 * The "✦ Show me around" chip, as the design draws it (`.chip.kisa`): Kisa's
 * soft green, no border, 13px. Draws nothing when there is no tour to run.
 */
export function ShowMeAround({ steps, label = 'Show me around', className }: ShowMeAroundProps) {
  const { tour, screenTour } = useKisa();
  if (!steps && !screenTour) return null;
  return (
    <button
      type="button"
      data-show-me-around=""
      onClick={() => tour(steps ?? screenTour?.steps() ?? [])}
      className={cn(
        'bg-kisa-soft text-kisa-deep hover:bg-kisa-soft/70 inline-flex min-h-9 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full px-[13px] py-[7px] text-[13px] font-medium',
        className,
      )}
    >
      <span aria-hidden="true">✦</span>
      {label}
    </button>
  );
}

/**
 * A tour step a **server** page can write: the target is a CSS selector (use a
 * `data-tour="…"` attribute and {@link tourTarget}) and the words are text or
 * markup. No callbacks, because nothing but data crosses into a client
 * component. A client screen that needs `then` uses `useFirstVisitTour`.
 */
export interface ScreenTourStep {
  el?: string;
  text: ReactNode;
  yes?: string;
  noSpot?: boolean;
}

export interface ScreenTourProps extends FirstVisitTourOptions {
  /** The screen's key: the tour runs once per browser per key. */
  id: string;
  steps: readonly ScreenTourStep[];
  /** Draw the "✦ Show me around" chip where this sits. Default true. */
  chip?: boolean;
  className?: string;
}

/**
 * A screen's guided tour in one line, from a server or a client page:
 *
 * ```tsx
 * <ScreenTour id="positions" steps={[{ el: tourTarget('money'), text: 'Your practice money.' }]} />
 * ```
 *
 * It registers the tour (so the orb offers it), runs it the first time this
 * browser opens the screen, and draws the "✦ Show me around" chip where it is
 * placed - in the design, at the right of the page-title row. Steps whose
 * element is not on the page are skipped, so a tour written for a full screen
 * still works on an empty one.
 */
export function ScreenTour({ id, steps, chip = true, className, ...options }: ScreenTourProps) {
  useFirstVisitTour(id, steps, options);
  return chip ? <ShowMeAround className={className} /> : null;
}
