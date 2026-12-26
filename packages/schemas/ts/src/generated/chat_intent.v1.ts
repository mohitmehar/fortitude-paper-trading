/* Generated from packages/schemas/json/chat_intent.v1.json by `make gen-schemas`. Do not edit. */

/**
 * What the model may return when it reads one message typed in Chat trade: which kind of thing he asked for, and the few values his own words named. It is a label, never an order: the model has no order tool, every number on the card that follows is computed by code, and code checks each value here against his words before using it. A value code cannot find in his words is dropped; a value the model chose renders amber until he confirms it (rule 4). A reply that fails this schema is treated as a question.
 */
export interface ChatIntent {
  /**
   * trade: open a trade now at the live price. limit: open a trade only when the price reaches a level he named. rule: something that should happen whenever a condition holds (an indicator, a percentage move, a time). backtest: how something would have done in the past. question: anything else.
   */
  kind: "trade" | "limit" | "rule" | "backtest" | "question";
  /**
   * The market his words name, or null. crude is oil, qqqx the Nasdaq 100, spyx the S&P 500, nvdax Nvidia, tslax Tesla, aaplx Apple.
   */
  instrument: "gold" | "silver" | "crude" | "qqqx" | "spyx" | "nvdax" | "tslax" | "aaplx" | null;
  /**
   * buy for up, long or buy; sell for down, short or sell; null when he did not say.
   */
  side: "buy" | "sell" | null;
  /**
   * Whole rupees he said he would risk or lose, digits only, exactly as he wrote them; null when he did not say.
   */
  rupees_at_risk: string | null;
  /**
   * The rupee price he named for the entry, digits only, exactly as he wrote it; null when he did not name one.
   */
  limit_price_rupees: string | null;
}
