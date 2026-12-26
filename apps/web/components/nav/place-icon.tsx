/**
 * The five places' icons, drawn for the phone tab bar only: a small line
 * drawing above each label, so a thumb finds a tab by shape before reading.
 * Decorative (the label names the tab), 24px, stroked in the text colour.
 */

export type PlaceIconName = 'home' | 'trade' | 'positions' | 'automate' | 'news';

const PATHS: Record<PlaceIconName, string> = {
  // a house
  home: 'M4 10.5 12 4l8 6.5V19a1 1 0 0 1-1 1h-4.5v-5.5h-5V20H5a1 1 0 0 1-1-1z',
  // up and down arrows: buy or sell
  trade: 'M8 19V6m0 0-3.5 3.5M8 6l3.5 3.5M16 5v13m0 0-3.5-3.5M16 18l3.5-3.5',
  // a stack of open trades
  positions: 'M4 7h16M4 12h16M4 17h10',
  // a spark: something runs for you
  automate:
    'M12 3v4m0 10v4M3 12h4m10 0h4M6.3 6.3l2.8 2.8m5.8 5.8 2.8 2.8m0-11.4-2.8 2.8m-5.8 5.8-2.8 2.8',
  // a folded paper
  news: 'M5 5h11v14H6a1 1 0 0 1-1-1zm11 4h3v9a1 1 0 0 1-2 0V9M8 9h5M8 12.5h5M8 16h3',
};

export function PlaceIcon({ name, className }: { name: PlaceIconName; className?: string }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 24 24"
      width={24}
      height={24}
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
    >
      <path d={PATHS[name]} />
    </svg>
  );
}
