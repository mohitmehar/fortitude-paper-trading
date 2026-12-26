/**
 * The words for "trading is paused", for a trader who trades by hand.
 *
 * The engine's refusal says "Resume a strategy to trade again", which means
 * nothing to someone with no strategy: the only way back is the STOP page. Any
 * screen that shows that sentence says this one instead.
 */
export const PAUSED_PLAIN = 'Trading is paused. Resume on the STOP page.';

const STRATEGY_RESUME =
  /Everything is stopped\. Resume a strategy to trade again\.?|Resume a strategy to trade again\.?/i;

/** The sentence with the strategy-only advice swapped for the STOP page. */
export function plainPaused(sentence: string): string {
  return sentence.replace(STRATEGY_RESUME, PAUSED_PLAIN);
}

/** True when the sentence is the engine's "everything is stopped" refusal. */
export function isPausedSentence(sentence: string): boolean {
  return STRATEGY_RESUME.test(sentence);
}
