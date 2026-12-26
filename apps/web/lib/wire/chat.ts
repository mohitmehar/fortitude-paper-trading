/**
 * `POST /v1/kisa/intent`: what Chat trade does with one message.
 *
 * A label and nothing more. The model chose `kind` and the values; the api
 * checked each against his words, dropped any number he did not type, and
 * listed in `amber` every value the model chose rather than found. Nothing here
 * is a card: the card comes from the engine's preview, as on the ticket.
 */

export const CHAT_KINDS = ['trade', 'limit', 'rule', 'backtest', 'question'] as const;
export type ChatKind = (typeof CHAT_KINDS)[number];

export const CHAT_FIELDS = ['instrument', 'side', 'rupees_at_risk', 'limit_price_rupees'] as const;
export type ChatField = (typeof CHAT_FIELDS)[number];

export interface ChatIntent {
  kind: ChatKind;
  /** The web's instrument id (`gold`, `silver`, `crude`, ...), or null. */
  instrument: string | null;
  side: 'buy' | 'sell' | null;
  /** Whole rupees he typed, as digits. */
  rupeesAtRisk: string | null;
  /** The rupee price he typed for a limit entry. */
  limitPriceRupees: string | null;
  /** Values the model chose: amber until he confirms them (rule 4). */
  amber: ChatField[];
  /** Values taken from the screen he typed on. */
  fromScreen: ChatField[];
  /** What a trade still needs before it can be a card. */
  missing: ChatField[];
  /** For a rule: his own words, copied by the api, for the rules reader. */
  ruleText: string | null;
  /** One sentence, written by the api's code. */
  say: string;
  /** True when the label could not be trusted and it fell back to a question. */
  fallback: boolean;
}
