/* Generated from packages/schemas/json/kisa_topic.v1.json by `make gen-schemas`. Do not edit. */

/**
 * What the model may return when code could not tell what a question to Kisa is about: one topic and one market, each from a fixed list. Code maps the topic to read-only tools. A reply that fails this schema is ignored (rule 4).
 */
export interface KisaTopic {
  topic:
    | "price"
    | "move"
    | "market_update"
    | "my_account"
    | "my_positions"
    | "my_results"
    | "my_orders"
    | "my_limits"
    | "calendar"
    | "market_hours"
    | "news"
    | "how_the_app_works"
    | "advice"
    | "action"
    | "other";
  market: "gold" | "silver" | "oil" | "nasdaq 100" | "s&p 500" | "nvidia" | "tesla" | "apple" | "none";
}
