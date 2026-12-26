/**
 * The design's `.asset` square: two letters for what is being traded. Gold and
 * silver use their element symbols, as the design does; the rest use a short
 * mark of the name. Decoration only: the name is always written beside it.
 */
const MARKS: Record<string, { mark: string; tone: string }> = {
  gold: { mark: 'Au', tone: 'bg-warn-bg text-amber' },
  silver: { mark: 'Ag', tone: 'bg-paper-2 text-fg-2' },
  crude: { mark: 'Oil', tone: 'bg-paper-2 text-fg' },
  qqqx: { mark: 'NQ', tone: 'bg-info-bg text-link' },
  spyx: { mark: 'SP', tone: 'bg-info-bg text-link' },
  nvdax: { mark: 'NV', tone: 'bg-kisa-soft text-kisa-deep' },
  tslax: { mark: 'TS', tone: 'bg-risk-band text-down' },
  aaplx: { mark: 'AP', tone: 'bg-paper-2 text-fg' },
};

/** A plain name ("Gold", "Nasdaq 100") to the id above, for screens that only have the name. */
const BY_NAME: readonly (readonly [RegExp, string])[] = [
  [/gold/i, 'gold'],
  [/silver/i, 'silver'],
  [/oil|crude/i, 'crude'],
  [/nasdaq|qqq/i, 'qqqx'],
  [/s&p|spy/i, 'spyx'],
  [/nvidia/i, 'nvdax'],
  [/tesla/i, 'tslax'],
  [/apple/i, 'aaplx'],
];

export function AssetBadge({ instrument, size = 44 }: { instrument: string; size?: number }) {
  const id = MARKS[instrument] ? instrument : BY_NAME.find(([re]) => re.test(instrument))?.[1];
  const found = (id === undefined ? undefined : MARKS[id]) ?? {
    mark: instrument.slice(0, 2),
    tone: 'bg-paper-2 text-fg',
  };
  return (
    <span
      aria-hidden="true"
      style={{ width: size, height: size }}
      className={`rounded-kisa-sm inline-flex shrink-0 items-center justify-center text-[15px] font-bold ${found.tone}`}
    >
      {found.mark}
    </span>
  );
}
