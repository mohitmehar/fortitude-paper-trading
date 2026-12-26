/**
 * The eight beta instruments: their ids, names and the two numbers the chart
 * needs to draw a drag.
 *
 * Money has no copy here. Contract values, fees, funding, the rupee rate and
 * every size come from the api (`lib/server/trade-api.ts`); the earlier copy
 * of them was already out of step with the database (a rupee rate of 83.4
 * against 90, a gold tick of 0.1 against 0.01) and has been removed.
 *
 * `maintenanceMarginFraction` is the one number left, and it is a **copy**: the
 * chart clamps a dragged stop with it so the line cannot be dropped somewhere
 * the engine would refuse. These are the values the instrument sync stores. The
 * engine still checks every card, so a stale value here makes a drag feel wrong
 * and never makes a trade wrong. A request to serve it from the api is in the
 * report that came with this change.
 *
 * Every value is a decimal **string**, so nothing here can be read as a float by
 * accident (R10). Plain names follow spec 04's T7 default.
 */

import type { Resolution } from './contracts';

export interface InstrumentSpec {
  id: string;
  /** What the ticker strip and the command bar show. */
  symbol: string;
  /** T7: the only name a trader ever sees: short, with no fund note in it. */
  plainName: string;
  /**
   * What it follows, when that is a fund and not the thing itself
   * ("Follows the SLV silver fund"). A separate, secondary line for where there
   * is room - never part of a sentence, so it cannot be lower-cased into one.
   */
  trackingNote?: string;
  tickSize: string;
  /** What the paper venue keeps back before a forced close. */
  maintenanceMarginFraction: string;
}

export const MAX_LEVERAGE = 5;

/** Spec 04: 1 minute is the default, daily the longest. */
export const RESOLUTIONS: readonly { id: Resolution; label: string }[] = [
  { id: '1m', label: '1 minute' },
  { id: '5m', label: '5 minutes' },
  { id: '15m', label: '15 minutes' },
  { id: '1h', label: '1 hour' },
  { id: '4h', label: '4 hours' },
  { id: '1d', label: 'Daily' },
];

export const DEFAULT_RESOLUTION: Resolution = '1m';

export const INSTRUMENTS: readonly InstrumentSpec[] = [
  {
    id: 'gold',
    symbol: 'Gold',
    plainName: 'Gold',
    tickSize: '0.01',
    maintenanceMarginFraction: '0.005',
  },
  {
    id: 'silver',
    symbol: 'Silver',
    plainName: 'Silver',
    trackingNote: 'Follows the SLV silver fund',
    tickSize: '0.01',
    maintenanceMarginFraction: '0.01',
  },
  {
    id: 'crude',
    symbol: 'Oil',
    plainName: 'Oil',
    trackingNote: 'Follows the USO oil fund',
    tickSize: '0.01',
    maintenanceMarginFraction: '0.02',
  },
  {
    id: 'qqqx',
    symbol: 'QQQX',
    plainName: 'Nasdaq 100',
    trackingNote: 'Follows the QQQ fund',
    tickSize: '0.01',
    maintenanceMarginFraction: '0.02',
  },
  {
    id: 'spyx',
    symbol: 'SPYX',
    plainName: 'S&P 500',
    trackingNote: 'Follows the SPY fund',
    tickSize: '0.01',
    maintenanceMarginFraction: '0.02',
  },
  {
    id: 'nvdax',
    symbol: 'NVDAX',
    plainName: 'Nvidia',
    tickSize: '0.01',
    maintenanceMarginFraction: '0.02',
  },
  {
    id: 'tslax',
    symbol: 'TSLAX',
    plainName: 'Tesla',
    tickSize: '0.01',
    maintenanceMarginFraction: '0.02',
  },
  {
    id: 'aaplx',
    symbol: 'AAPLX',
    plainName: 'Apple',
    tickSize: '0.01',
    maintenanceMarginFraction: '0.02',
  },
];

export function findInstrument(id: string): InstrumentSpec | undefined {
  return INSTRUMENTS.find((i) => i.id === id);
}

/** The names a trader types in a URL, mapped to the instrument ids the app uses. */
const ALIASES: Readonly<Record<string, string>> = {
  oil: 'crude',
  'crude-oil': 'crude',
  nasdaq: 'qqqx',
  qqq: 'qqqx',
  sp500: 'spyx',
  spy: 'spyx',
  nvidia: 'nvdax',
  tesla: 'tslax',
  apple: 'aaplx',
};

export function instrumentAlias(name: string): string | undefined {
  return ALIASES[name.toLowerCase()];
}

export function isResolution(value: string): value is Resolution {
  return RESOLUTIONS.some((r) => r.id === value);
}

/**
 * The name with any "(tracks the SLV silver fund)" note taken off. The api's
 * display names still carry the note for two instruments, so any screen that
 * prints a name it was sent runs it through here: the note is for a details
 * line, not for a sentence.
 */
export function shortInstrumentName(name: string): string {
  return name.replace(/\s*\((?:tracks|follows)\b[^)]*\)/gi, '').trim();
}

/**
 * Other things a trader (or an old link) calls an instrument. The chart route
 * only knows the ids above; `/trade/chart/oil` should open crude, not 404.
 */
const ID_ALIASES: Readonly<Record<string, string>> = {
  oil: 'crude',
  wti: 'crude',
  'crude-oil': 'crude',
  xau: 'gold',
  xag: 'silver',
  slv: 'silver',
  nasdaq: 'qqqx',
  qqq: 'qqqx',
  nasdaq100: 'qqqx',
  sp500: 'spyx',
  spy: 'spyx',
  nvidia: 'nvdax',
  nvda: 'nvdax',
  tesla: 'tslax',
  tsla: 'tslax',
  apple: 'aaplx',
  aapl: 'aaplx',
};

/** The instrument id a path segment means, or null when it names none. */
export function resolveInstrumentId(segment: string): string | null {
  const key = segment.trim().toLowerCase();
  if (findInstrument(key) !== undefined) return key;
  const alias = ID_ALIASES[key] ?? ID_ALIASES[key.replace(/[\s_]+/g, '-')];
  if (alias !== undefined) return alias;
  const bySymbol = INSTRUMENTS.find((i) => i.symbol.toLowerCase() === key);
  return bySymbol?.id ?? null;
}
