/**
 * Chat trade's pure decisions, kept out of the component so they are tested
 * without a page. Nothing here computes money: every figure on a chat card is
 * the engine's preview, as on the ticket.
 */

import { findInstrument } from './instruments';
import type { ChatField, ChatIntent } from './wire/chat';

/** What a chat card can ask him to confirm: the intent's fields, plus the stop code picked. */
export type CardAmber = ChatField | 'stop';

/**
 * The values on a trade card that stay amber until he taps them (rule 4).
 *
 * Every value the model chose (the api's `amber`), and the stop, which code
 * placed from his size and he has not looked at yet. The market and side are
 * amber only when the api could not find them in his words, or the market came
 * from the screen he was on.
 *
 * The rupees at risk are never amber: every trade uses the stop he set at
 * sign-up (Option A), which is his own figure, not one Kisa chose. A model
 * guess at them is dropped here rather than shown.
 */
export function cardAmber(intent: ChatIntent): CardAmber[] {
  // A market taken from the screen was never typed: amber too, so a stale page
  // cannot put the wrong market on a card without him seeing it.
  const out: CardAmber[] = intent.amber.filter((f) => f !== 'rupees_at_risk');
  for (const f of intent.fromScreen) if (!out.includes(f) && f !== 'rupees_at_risk') out.push(f);
  out.push('stop');
  return out;
}

/** A trade or limit the api left nothing missing on, so a card can be built. */
export function buildsCard(intent: ChatIntent): boolean {
  return (
    (intent.kind === 'trade' || intent.kind === 'limit') &&
    intent.missing.length === 0 &&
    intent.instrument !== null &&
    intent.side !== null &&
    (intent.kind === 'trade' || intent.limitPriceRupees !== null)
  );
}

/**
 * His own previous message, for a follow-up. Only ever a message he typed:
 * nothing Kisa said goes back up (rule 3).
 */
export function previousWords(said: readonly string[]): string | undefined {
  return said.length === 0 ? undefined : said[said.length - 1];
}

/** Starter messages, one of each kind Chat trade understands. */
export const CHAT_SUGGESTIONS = [
  'Buy gold, risk 500',
  'Buy silver if it drops to ₹4,000',
  'Buy gold when RSI is under 30',
  'Why is gold moving today?',
] as const;

/**
 * The market on the screen he opened the orb's chat from, if one is on it: a
 * chart's market, or the ticket's or card's `instrument`. Code reads the URL;
 * nothing he typed is involved.
 */
export function screenInstrument(pathname: string, search: string): string | undefined {
  const chart = /^\/trade\/chart\/([A-Za-z0-9_-]{1,40})/.exec(pathname);
  const id = chart?.[1] ?? new URLSearchParams(search).get('instrument') ?? undefined;
  return id !== undefined && findInstrument(id) !== undefined ? id : undefined;
}
