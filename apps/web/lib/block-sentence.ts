import type { PreviewResponse } from './contracts';

/**
 * The one sentence that says why a draft cannot be placed (rule 5).
 *
 * The risk engine can fail several checks at once, and the api puts one of
 * them in `blockReason`. When the trade risks more than his per-trade limit
 * (check 2), that is the sentence to lead with: it names the limit in rupees
 * and is the thing he can change. Otherwise the api's own sentence stands.
 * Words are the engine's, never ours; this only chooses which one to show.
 */
const PER_TRADE_CHECK = 2;

export function blockSentence(
  preview: Pick<PreviewResponse, 'allowed' | 'checks' | 'blockReason'>,
): string | undefined {
  if (preview.allowed) return undefined;
  const failed = preview.checks.filter(
    (c) => !c.passed && c.reason !== undefined && c.reason !== '',
  );
  const perTrade = failed.find((c) => c.id === PER_TRADE_CHECK);
  return perTrade?.reason ?? preview.blockReason ?? failed[0]?.reason;
}
