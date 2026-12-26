import { unstable_rethrow } from 'next/navigation';

import { decodeInstruments, type InstrumentRow, type PositionRow } from '../api/decode/trade';
import { apiGet } from '../api/transport';

import { priceToPaise } from './prices';

/**
 * Rupees per unit for the prices a position row carries in dollars (rule 1).
 *
 * The positions read has the entry, mark, stop and target in dollars only. The
 * api's own rate (an instrument's mark in paise over its mark in dollars) turns
 * each into rupees, the same rate `rupeesToPrice` uses for a stop he types, so
 * the figure he reads and the figure he types are one price. Server only. A
 * position whose instrument has no rate gets no rupee prices, and the screen
 * leaves the label out rather than guess.
 */
export interface RupeePrices {
  entry: string | null;
  mark: string | null;
  stop: string | null;
  target: string | null;
}

function one(price: string | null, row: InstrumentRow): string | null {
  if (price === null || row.mark === null || row.markPaise === null) return null;
  return priceToPaise(price, row.mark, row.markPaise)?.toString() ?? null;
}

export function rupeePricesFor(
  positions: readonly PositionRow[],
  instruments: readonly InstrumentRow[],
): Record<string, RupeePrices> {
  const out: Record<string, RupeePrices> = {};
  for (const p of positions) {
    const row = instruments.find((i) => i.symbol === p.symbol);
    if (row === undefined) continue;
    out[p.symbol] = {
      entry: one(p.averageEntry, row),
      mark: one(p.mark, row),
      stop: one(p.stopPrice, row),
      target: one(p.targetPrice, row),
    };
  }
  return out;
}

/** The instruments read, soft: without it the rupee labels are simply absent. */
export async function readInstruments(): Promise<InstrumentRow[]> {
  try {
    return decodeInstruments(await apiGet('/v1/instruments')) ?? [];
  } catch (error) {
    unstable_rethrow(error);
    return [];
  }
}
