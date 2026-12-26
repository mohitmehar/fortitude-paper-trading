import type { RunAutonomy } from '../../lib/wire/trust';

/**
 * "Who is trading what": one row per market that something is trading.
 *
 * Built from two server answers and nothing else - the runs `GET /v1/limits`
 * lists (each with its market) and his open positions. The server is what
 * enforces one owner per market (`instrument_owner`); this only groups what it
 * already said, so if two ever share a market, both rows show rather than one
 * being picked.
 *
 * A position on a market no run holds is his own trade, "You, by hand". A
 * position on a market a run holds is that run's, so it is not listed twice.
 */

export type OwnerKind = 'rules' | 'strategy' | 'agent' | 'manual';

export interface MarketOwner {
  market: string;
  who: string;
  kind: OwnerKind;
  paused: boolean;
}

const KIND_LABEL: Record<OwnerKind, string> = {
  rules: 'Your rule',
  strategy: 'Tested strategy',
  agent: 'Event agent',
  manual: 'Your open trade',
};

export function ownerLabel(kind: OwnerKind): string {
  return KIND_LABEL[kind];
}

/** "Gold, Silver" -> ["Gold", "Silver"]: an agent run names every market it covers. */
function markets(instrument: string): string[] {
  return instrument
    .split(',')
    .map((m) => m.trim())
    .filter((m) => m.length > 0);
}

export function marketOwners(
  runs: readonly RunAutonomy[],
  openMarkets: readonly string[],
): MarketOwner[] {
  const out: MarketOwner[] = [];
  const held = new Set<string>();
  for (const run of runs) {
    for (const market of markets(run.instrument)) {
      // The agent's run may carry its generic internal name ("Thesis agent");
      // the screens call it the Event agent (design automate.html, GAPS P2-5).
      const who =
        run.kind === 'agent' && /^thesis agent$/i.test(run.name.trim()) ? 'Event agent' : run.name;
      out.push({ market, who, kind: run.kind, paused: run.paused !== undefined });
      held.add(market.toLowerCase());
    }
  }
  const seen = new Set<string>();
  for (const market of openMarkets) {
    const key = market.trim().toLowerCase();
    if (key === '' || held.has(key) || seen.has(key)) continue;
    seen.add(key);
    out.push({ market: market.trim(), who: 'You, by hand', kind: 'manual', paused: false });
  }
  return out;
}
