import { cn } from '@fortitude/ui';

import { API_SYMBOL } from '@/lib/api/symbols';

/**
 * The little square that stands for an instrument (`.asset` in the design):
 * Au, Ag, Oil, or US for the stock trackers. Decoration; the name beside it
 * is what is read out.
 */

const MARKS: Readonly<Record<string, { text: string; tone: string }>> = {
  gold: { text: 'Au', tone: 'bg-warn-bg text-amber' },
  silver: { text: 'Ag', tone: 'bg-paper-2 text-fg-2' },
  crude: { text: 'Oil', tone: 'bg-fg text-white' },
};

const BY_API: Readonly<Record<string, string>> = Object.fromEntries(
  Object.entries(API_SYMBOL).map(([id, api]) => [api, id]),
);

/** Takes either the app's id ("gold") or the api's symbol. */
export function AssetMark({ symbol, className }: { symbol: string; className?: string }) {
  const id = BY_API[symbol] ?? symbol;
  const mark = MARKS[id] ?? { text: 'US', tone: 'bg-info-bg text-go' };
  return (
    <span
      aria-hidden="true"
      className={cn(
        'grid size-9 shrink-0 place-items-center rounded-[11px] text-xs font-bold',
        mark.tone,
        className,
      )}
    >
      {mark.text}
    </span>
  );
}
