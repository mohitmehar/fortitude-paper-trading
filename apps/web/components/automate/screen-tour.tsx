'use client';

import { ShowMeAround, useFirstVisitTour } from '../kisa';

/**
 * A screen's first-visit tour and its "Show me around" chip, for a server page.
 *
 * Steps are plain strings and CSS selectors so a server component can pass
 * them. Every word is fixed copy written here in the app; Kisa explains the
 * screen and never acts on it.
 */
export interface ScreenTourStep {
  el?: string;
  text: string;
}

export function ScreenTour({ tourKey, steps }: { tourKey: string; steps: ScreenTourStep[] }) {
  useFirstVisitTour(tourKey, steps);
  return <ShowMeAround />;
}
