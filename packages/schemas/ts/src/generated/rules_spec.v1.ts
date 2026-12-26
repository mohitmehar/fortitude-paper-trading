/* Generated from packages/schemas/json/rules_spec.v1.json by `make gen-schemas`. Do not edit. */

/**
 * This interface was referenced by `FortitudeRulesSpec`'s JSON-Schema
 * via the `definition` "rules_condition".
 */
export type RulesCondition =
  | {
      type: "price_change";
      window_hours: number;
      op: "<=" | ">=";
      pct: RulesDecimal;
    }
  | {
      type: "ma";
      kind: "sma" | "ema";
      period: number;
      op: "above" | "below" | "crosses_above" | "crosses_below";
    }
  | {
      type: "rsi";
      period: number;
      op: "<" | ">" | "crosses_above" | "crosses_below";
      level: number;
    }
  | {
      type: "range_break";
      days: number;
      op: "breaks_high" | "breaks_low";
    }
  | {
      type: "time_of_day";
      op: "at" | "after" | "before";
      time: string;
      tz: "UTC" | "Asia/Kolkata" | "America/New_York";
    }
  | {
      type: "weekday";
      /**
       * @minItems 1
       */
      days: [
        "mon" | "tue" | "wed" | "thu" | "fri" | "sat" | "sun",
        ...("mon" | "tue" | "wed" | "thu" | "fri" | "sat" | "sun")[]
      ];
      tz: "UTC" | "Asia/Kolkata" | "America/New_York";
    }
  | {
      type: "us_session";
      state: "opens" | "closes" | "is_open" | "is_shut";
    }
  | {
      type: "price_level";
      op: "crosses_above" | "crosses_below";
      price: RulesDecimal;
    };
/**
 * This interface was referenced by `FortitudeRulesSpec`'s JSON-Schema
 * via the `definition` "rules_decimal".
 */
export type RulesDecimal = string;

/**
 * A strategy written in Fortitude's own rule vocabulary (Module 8 grammar, the subset the backtester runs: daily, hourly and 15-minute bars): cases of AND-joined conditions with a required stop. Every number that touches money is a decimal string, never a JSON number. Written by a person; the assistant never emits code. Sits beside strategy_spec.v1, which still describes the pre-pivot perps vocabulary.
 */
export interface FortitudeRulesSpec {
  name: string;
  version: number;
  /**
   * One instrument per strategy, by Fortitude's internal key (for example GOLD, NASDAQ100, SP500).
   */
  instrument: string;
  /**
   * The bar the rules read. Daily by default. Anything with a clock, a session, or a window under a day needs 1h or 15m; the engine refuses a mismatch rather than guess.
   */
  timeframe: "1d" | "1h" | "15m";
  /**
   * @minItems 1
   * @maxItems 5
   */
  cases:
    | [RulesCase]
    | [RulesCase, RulesCase]
    | [RulesCase, RulesCase, RulesCase]
    | [RulesCase, RulesCase, RulesCase, RulesCase]
    | [RulesCase, RulesCase, RulesCase, RulesCase, RulesCase];
  source?: RulesSource;
}
/**
 * This interface was referenced by `FortitudeRulesSpec`'s JSON-Schema
 * via the `definition` "rules_case".
 */
export interface RulesCase {
  id: string;
  label: string;
  direction: "long" | "short";
  entry: RulesConditionList;
  stop: {
    pct_from_entry: RulesDecimal;
  };
  target?: {
    pct_from_entry: RulesDecimal;
  };
  time_exit?: {
    after_days?: number;
    /**
     * Whole hours held; needs an intraday timeframe.
     */
    after_hours?: number;
  };
  signal_exit?: RulesConditionList;
}
/**
 * This interface was referenced by `FortitudeRulesSpec`'s JSON-Schema
 * via the `definition` "rules_condition_list".
 */
export interface RulesConditionList {
  /**
   * @minItems 1
   * @maxItems 3
   */
  all_of: [RulesCondition] | [RulesCondition, RulesCondition] | [RulesCondition, RulesCondition, RulesCondition];
}
/**
 * Shown on the card as 'Replicates: ...'. An idea and a link, never code.
 *
 * This interface was referenced by `FortitudeRulesSpec`'s JSON-Schema
 * via the `definition` "rules_source".
 */
export interface RulesSource {
  idea: string;
  url: string;
}
