import { isFailure, loadInstruments } from './trade-api';
import { rupeesToPrice } from './prices';

/**
 * Move stop, in rupees (rule 1).
 *
 * The trader types the stop as rupees a unit, the same price the ticket takes.
 * The browser never converts it: this turns the text into the dollar price the
 * api takes, with `rupeesToPrice` at the api's own rate (the one the ticket
 * uses), snapped to the tick. Server only.
 */

/** "3,49,600", "₹ 349600.5", "349600" -> integer paise as text; null when it is not a price. */
export function rupeeTextToPaise(text: string): string | null {
  const cleaned = text.replace(/[₹,\s]/g, '').replace(/^rs\.?/i, '');
  const match = /^(\d+)(?:\.(\d{1,2}))?$/.exec(cleaned);
  if (match === null) return null;
  const paise = `${match[1]}${(match[2] ?? '').padEnd(2, '0')}`.replace(/^0+(?=\d)/, '');
  return /^[1-9]\d*$/.test(paise) ? paise : null;
}

export type StopInDollars =
  { ok: true; usd: string } | { ok: false; status: number; detail: string };

export async function stopInDollars(
  request: Request,
  symbol: string,
  rupees: unknown,
): Promise<StopInDollars> {
  const paise = typeof rupees === 'string' ? rupeeTextToPaise(rupees) : null;
  if (paise === null) {
    return {
      ok: false,
      status: 422,
      detail: 'Type the new stop as a rupee price. A stop cannot be removed.',
    };
  }
  const instruments = await loadInstruments(request);
  if (isFailure(instruments)) {
    return {
      ok: false,
      status: instruments.failure.status,
      detail: 'The price could not be read just now. Try again.',
    };
  }
  const row = instruments.find((i) => i.symbol === symbol);
  if (row === undefined || row.mark === null || row.markPaise === null) {
    return {
      ok: false,
      status: 503,
      detail: 'There is no rupee price for this right now, so the stop cannot be priced.',
    };
  }
  const usd = rupeesToPrice(BigInt(paise), row.mark, row.markPaise, row.tickSize);
  if (usd === null) {
    return {
      ok: false,
      status: 503,
      detail: 'There is no rupee price for this right now, so the stop cannot be priced.',
    };
  }
  return { ok: true, usd };
}
