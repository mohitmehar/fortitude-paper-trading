import { cn } from '@fortitude/ui';

/**
 * The design's small square market mark ("Au", "Ag", "Oil", "US").
 *
 * Read from the plain market name the api sends ("Gold", "Silver", ...), so it
 * is a label and nothing else: a name it does not know gets its first two
 * letters rather than a guess.
 */
const MARKS: Record<string, { mark: string; tone: string }> = {
  gold: { mark: 'Au', tone: 'bg-warn-bg text-amber' },
  silver: { mark: 'Ag', tone: 'bg-hover text-fg-2' },
  oil: { mark: 'Oil', tone: 'bg-fg text-white' },
};

export function assetMark(instrument: string): { mark: string; tone: string } {
  const key = instrument.trim().toLowerCase();
  for (const [name, mark] of Object.entries(MARKS)) {
    if (key.startsWith(name)) return mark;
  }
  return { mark: instrument.trim().slice(0, 2).toUpperCase() || '·', tone: 'bg-info-bg text-link' };
}

export function AssetBadge({ instrument, className }: { instrument: string; className?: string }) {
  const { mark, tone } = assetMark(instrument);
  return (
    <span
      aria-hidden="true"
      className={cn(
        'rounded-kisa-sm grid size-10 shrink-0 place-items-center text-[12px] font-bold',
        tone,
        className,
      )}
    >
      {mark}
    </span>
  );
}
