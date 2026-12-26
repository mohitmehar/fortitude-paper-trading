/**
 * What the command bar does with typed words: find the screen they name.
 *
 * Pure code, no model call. It matches against the app's real routes and the
 * eight instruments in `lib/instruments.ts`, and nothing else, so a match can
 * only ever be a page that exists. It navigates; it never trades. A typed
 * "buy gold" opens the gold chart, where the trader still builds a card with a
 * stop and slides to approve.
 */

import { INSTRUMENTS } from './instruments';

export interface CommandTarget {
  href: string;
  /** What the bar tells him it is opening. */
  label: string;
}

interface Destination extends CommandTarget {
  words: readonly string[];
}

/** Every signed-in screen a trader can be sent to, with the words that name it. */
const SCREENS: readonly Destination[] = [
  { href: '/stop', label: 'STOP', words: ['stop', 'stop all', 'halt', 'panic', 'kill'] },
  { href: '/home', label: 'Home', words: ['home', 'dashboard', 'start'] },
  {
    href: '/positions',
    label: 'Positions',
    words: ['positions', 'position', 'open trades', 'my trades', 'pnl', 'p&l'],
  },
  {
    href: '/trade/ticket',
    label: 'Trade ticket',
    words: ['trade', 'ticket', 'new trade', 'buy', 'sell', 'long', 'short'],
  },
  {
    href: '/strategies',
    label: 'Strategies',
    words: ['strategies', 'strategy', 'marketplace', 'market place'],
  },
  { href: '/automate', label: 'Automate', words: ['automate', 'automation', 'auto'] },
  { href: '/rules', label: 'My rules', words: ['rules', 'rule', 'my rules'] },
  { href: '/agent', label: 'Agent', words: ['agent', 'thesis', 'thesis agent'] },
  { href: '/news', label: 'News', words: ['news', 'headlines'] },
  {
    href: '/news#news-calendar',
    label: 'Calendar: what is coming this week',
    words: ['calendar', 'events', 'this week', 'economic calendar', 'schedule'],
  },
  {
    href: '/alerts',
    label: 'Alerts',
    words: ['alerts', 'alert', 'activity', 'notifications', 'history'],
  },
  {
    href: '/orders',
    label: 'Why did this happen',
    words: ['why', 'orders', 'order history', 'why did this happen', 'trace'],
  },
  { href: '/limits', label: 'Limits', words: ['limits', 'limit', 'loss limit', 'daily limit'] },
  { href: '/settings', label: 'Settings', words: ['settings', 'setting', 'preferences'] },
  {
    href: '/settings#limits',
    label: 'Quiet hours',
    words: ['quiet hours', 'quiet', 'sleep', 'do not disturb', 'night'],
  },
  {
    href: '/settings#sessions',
    label: 'Signed-in devices',
    words: ['devices', 'sessions', 'signed in devices'],
  },
  { href: '/feedback', label: 'Feedback', words: ['feedback', 'help', 'support', 'bug'] },
];

/** Extra names a trader types for an instrument, beyond its id and symbol. */
const ALIASES: Record<string, readonly string[]> = {
  gold: ['xau'],
  silver: ['xag', 'slv'],
  crude: ['oil', 'crude oil', 'wti'],
  qqqx: ['qqq', 'nasdaq', 'nasdaq 100'],
  spyx: ['spy', 's&p', 's&p 500', 'sp500'],
  nvdax: ['nvda', 'nvidia'],
  tslax: ['tsla', 'tesla'],
  aaplx: ['aapl', 'apple'],
};

const CHARTS: readonly Destination[] = INSTRUMENTS.map((i) => ({
  href: `/trade/chart/${i.id}`,
  label: `${i.symbol} chart`,
  words: [i.id, i.symbol.toLowerCase(), ...(ALIASES[i.id] ?? [])],
}));

function normalise(text: string): string {
  return text.toLowerCase().replace(/\s+/g, ' ').trim();
}

/**
 * The screen the typed text names, or `null`.
 *
 * An instrument wins over a screen word ("buy gold" is the gold chart, not the
 * ticket); after that, an exact phrase beats a whole word, which beats the
 * start of a word, so "pos" finds Positions and "s" alone finds nothing.
 */
export function matchCommand(text: string): CommandTarget | null {
  const q = normalise(text);
  if (q.length < 2) return null;
  const tokens = q.split(' ');

  for (const group of [CHARTS, SCREENS]) {
    const exact = group.find((d) => d.words.includes(q));
    if (exact) return { href: exact.href, label: exact.label };
  }
  for (const group of [CHARTS, SCREENS]) {
    const word = group.find((d) => d.words.some((w) => !w.includes(' ') && tokens.includes(w)));
    if (word) return { href: word.href, label: word.label };
  }
  if (q.length >= 3 && tokens.length === 1) {
    for (const group of [CHARTS, SCREENS]) {
      const prefix = group.find((d) => d.words.some((w) => w.startsWith(q)));
      if (prefix) return { href: prefix.href, label: prefix.label };
    }
  }
  return null;
}

/** How well one destination answers the typed words; 0 is not at all. */
function score(d: Destination, q: string, tokens: readonly string[]): number {
  if (d.words.includes(q)) return 100;
  if (d.words.some((w) => !w.includes(' ') && tokens.includes(w))) return 80;
  if (d.words.some((w) => w.startsWith(q))) return 60;
  if (d.label.toLowerCase().includes(q)) return 40;
  const partial = tokens.some(
    (t) => t.length >= 2 && d.words.some((w) => w.split(' ').some((p) => p.startsWith(t))),
  );
  return partial ? 30 : 0;
}

/** A starting list for an empty box: the places a trader goes most. */
export const SUGGESTED: readonly CommandTarget[] = [
  { href: '/positions', label: 'Positions' },
  { href: '/trade/ticket', label: 'Trade ticket' },
  { href: '/trade/chart/gold', label: 'Gold chart' },
  { href: '/news#news-calendar', label: 'Calendar: what is coming this week' },
  { href: '/limits', label: 'Limits' },
  { href: '/settings#limits', label: 'Quiet hours' },
];

/**
 * Every screen the typed words could mean, best first, at most `max`. An
 * instrument ties ahead of a screen word ("buy gold" lists the gold chart
 * first). An empty box lists {@link SUGGESTED}; words that name nothing give an
 * empty list, which the bar answers with a plain sentence.
 */
export function searchCommands(text: string, max = 6): CommandTarget[] {
  const q = normalise(text);
  // One letter names nothing yet: keep offering the usual places.
  if (q.length < 2) return [...SUGGESTED];
  const tokens = q.split(' ');
  const ranked = [...CHARTS, ...SCREENS]
    .map((d, order) => ({ d, order, points: score(d, q, tokens) }))
    .filter((r) => r.points > 0)
    .sort((a, b) => b.points - a.points || a.order - b.order);
  return ranked.slice(0, max).map(({ d }) => ({ href: d.href, label: d.label }));
}
