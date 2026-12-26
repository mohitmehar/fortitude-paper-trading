'use client';

import { ShowMeAround, useFirstVisitTour, type KisaTourStep } from '../kisa';

/**
 * A screen's first-visit tour and its "Show me around" chip, for a server
 * component that cannot call the hook itself. Kisa only points and explains:
 * every step's words are passed in here and none of them carries a figure.
 */
export function ScreenTour({
  tourKey,
  steps,
  className,
}: {
  tourKey: string;
  steps: readonly KisaTourStep[];
  className?: string;
}) {
  useFirstVisitTour(tourKey, steps);
  return <ShowMeAround steps={steps} className={className} />;
}
