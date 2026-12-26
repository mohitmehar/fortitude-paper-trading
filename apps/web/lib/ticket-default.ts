import { API_SYMBOL } from '@/lib/api/symbols';
import { INSTRUMENTS } from '@/lib/instruments';

/**
 * Which market the ticket opens on: the first, in the app's own order, that is
 * OPEN right now and has no open trade of his, so the starting trade is one he
 * can place. Pure, so the rule is tested without a page.
 *
 * `open` is what the api says about each symbol (`marketOpen`); a market it
 * does not mention is not counted as open. `held` is the symbols he has a trade
 * in. When no market qualifies the ticket still opens (on the first he does not
 * hold, else the first) and `none` is set, so the page can say so plainly.
 */
export interface TicketDefault {
  id: string;
  none: boolean;
  /** Why none qualified: every open market is held, or nothing is open at all. */
  why: 'all_held' | 'all_shut' | null;
}

export function pickTicketDefault(
  open: ReadonlyMap<string, boolean> | null,
  held: ReadonlySet<string>,
): TicketDefault {
  const apiSymbol = (id: string) => API_SYMBOL[id] ?? id;
  // Markets could not be read: say nothing we do not know, keep the old rule.
  if (open === null) {
    const first = INSTRUMENTS.find((i) => !held.has(apiSymbol(i.id))) ?? INSTRUMENTS[0];
    return { id: first.id, none: false, why: null };
  }
  const free = INSTRUMENTS.find(
    (i) => open.get(apiSymbol(i.id)) === true && !held.has(apiSymbol(i.id)),
  );
  if (free !== undefined) return { id: free.id, none: false, why: null };
  const anyOpen = INSTRUMENTS.some((i) => open.get(apiSymbol(i.id)) === true);
  const notHeld = INSTRUMENTS.find((i) => !held.has(apiSymbol(i.id)));
  return {
    id: (notHeld ?? INSTRUMENTS[0]).id,
    none: true,
    why: anyOpen ? 'all_held' : 'all_shut',
  };
}
