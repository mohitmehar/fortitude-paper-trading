/**
 * The Review links of the two screens that build a trade by hand: the Simple
 * trade screen and the chart. Both reach the card through `draftToQuery`, so
 * the leverage he picked travels with every other choice and the card opens
 * on it. The card parses the link again (`parseDraft`), which clamps the level
 * to 1x-5x whatever the URL says (rule 2).
 *
 * Only prices and the rupees he accepts losing travel, never a computed
 * figure: the card asks the engine again.
 */

import type { OrderType, PreviewResponse, Side } from './contracts';
import { draftToQuery } from './draft';

/** The Simple trade screen: the prices the server sent back, so a typed rupee stop reaches the card as the engine read it. */
export function ticketReviewHref(input: {
  instrument: string;
  side: Side;
  preview: Pick<PreviewResponse, 'requestedMaxLossPaise' | 'entry' | 'stop' | 'target'> | null;
  orderType: OrderType;
  leverage: number;
}): string {
  const { preview } = input;
  if (preview === null) return '#';
  return `/trade/card?${draftToQuery({
    instrument: input.instrument,
    side: input.side,
    maxLossPaise: preview.requestedMaxLossPaise,
    entry: input.orderType === 'market' ? undefined : preview.entry,
    stop: preview.stop,
    target: preview.target,
    leverage: input.leverage,
    orderType: input.orderType,
    from: 'ticket',
  })}`;
}

/** The chart: the lines where he left them, as a limit at the entry line. */
export function chartReviewHref(input: {
  instrument: string;
  side: Side;
  maxLossPaise: string;
  entry: string;
  stop: string;
  target: string;
  leverage: number;
}): string {
  return `/trade/card?${draftToQuery({
    instrument: input.instrument,
    side: input.side,
    maxLossPaise: input.maxLossPaise,
    entry: input.entry,
    stop: input.stop,
    target: input.target,
    leverage: input.leverage,
    orderType: 'limit',
    from: 'chart',
  })}`;
}
