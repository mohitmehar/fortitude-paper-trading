/* Generated from packages/schemas/json/strategy_spec.v1.json by `make gen-schemas`. Do not edit. */

/**
 * Which contracts the strategy watches. All must be perpetuals on the chosen venue.
 *
 * This interface was referenced by `FortitudeStrategySpec`'s JSON-Schema
 * via the `definition` "universe".
 */
export type Universe =
  | {
      type: "symbols";
      /**
       * @minItems 1
       * @maxItems 100
       */
      symbols: [string, ...string[]];
    }
  | {
      type: "watchlist";
      id: string;
    }
  | {
      type: "class";
      /**
       * Every active perp of this kind on the venue. COMMODITY, INDEX and FX are the TradFi perps.
       */
      underlying_class: "CRYPTO" | "COMMODITY" | "INDEX" | "FX";
      /**
       * Keep only the most traded, so an untradeable long tail is excluded.
       */
      top_by_volume?: number;
    };
/**
 * Bar size the strategy is evaluated on. Perps trade continuously, so bars are anchored to the UTC epoch with no session breaks.
 *
 * This interface was referenced by `FortitudeStrategySpec`'s JSON-Schema
 * via the `definition` "timeframe".
 */
export type Timeframe = "1m" | "5m" | "15m" | "30m" | "1h" | "4h" | "12h" | "1d";
/**
 * This interface was referenced by `FortitudeStrategySpec`'s JSON-Schema
 * via the `definition` "condition".
 */
export type Condition = Comparison | ConditionGroup;
/**
 * One side of a comparison.
 *
 * This interface was referenced by `FortitudeStrategySpec`'s JSON-Schema
 * via the `definition` "operand".
 */
export type Operand =
  | {
      /**
       * "mark" is the venue's reference price, which is what liquidation is assessed on; "index" is the underlying spot index.
       */
      price: "open" | "high" | "low" | "close" | "mark" | "index";
    }
  | {
      /**
       * Perp-specific series. "basis" is mark minus index, the premium the perp trades at.
       */
      field: "volume" | "turnover" | "open_interest" | "funding_rate" | "basis";
    }
  | {
      const: number;
    }
  | IndicatorOperand;
/**
 * An indicator value at the current bar. The engine computes these; the chart draws the engine's values as a custom study so the two cannot disagree.
 *
 * This interface was referenced by `FortitudeStrategySpec`'s JSON-Schema
 * via the `definition` "indicatorOperand".
 */
export type IndicatorOperand =
  | {
      indicator: "sma" | "ema";
      period: number;
      source?: "open" | "high" | "low" | "close" | "mark";
      multiplier?: number;
    }
  | {
      indicator: "sma_volume";
      period: number;
      /**
       * "Twice the usual volume" is sma_volume period 20, multiplier 2.
       */
      multiplier?: number;
    }
  | {
      indicator: "rsi";
      period: number;
      source?: "open" | "high" | "low" | "close" | "mark";
    }
  | {
      indicator: "macd";
      fast?: number;
      slow?: number;
      signal?: number;
      output: "macd" | "signal" | "histogram";
      source?: "open" | "high" | "low" | "close" | "mark";
    }
  | {
      indicator: "bollinger";
      period: number;
      std_dev?: number;
      band: "upper" | "middle" | "lower";
      source?: "open" | "high" | "low" | "close" | "mark";
    }
  | {
      indicator: "atr";
      period: number;
      /**
       * Volatility-scaled stops are the usual way to size a perp stop, so ATR is first class.
       */
      multiplier?: number;
    }
  | {
      indicator: "vwap";
      multiplier?: number;
      /**
       * Perps have no exchange session, so VWAP anchors to the UTC day. The validator rejects it on 12h and 1d bars, where it would just restate the bar.
       */
      anchor?: "utc_day";
    };
/**
 * Conditions combined with all (AND) or any (OR). Groups nest.
 *
 * This interface was referenced by `FortitudeStrategySpec`'s JSON-Schema
 * via the `definition` "conditionGroup".
 */
export type ConditionGroup =
  | {
      /**
       * @minItems 1
       * @maxItems 20
       */
      all:
        | [Condition]
        | [Condition, Condition]
        | [Condition, Condition, Condition]
        | [Condition, Condition, Condition, Condition]
        | [Condition, Condition, Condition, Condition, Condition]
        | [Condition, Condition, Condition, Condition, Condition, Condition]
        | [Condition, Condition, Condition, Condition, Condition, Condition, Condition]
        | [Condition, Condition, Condition, Condition, Condition, Condition, Condition, Condition]
        | [Condition, Condition, Condition, Condition, Condition, Condition, Condition, Condition, Condition]
        | [Condition, Condition, Condition, Condition, Condition, Condition, Condition, Condition, Condition, Condition]
        | [
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition
          ]
        | [
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition
          ]
        | [
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition
          ]
        | [
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition
          ]
        | [
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition
          ]
        | [
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition
          ]
        | [
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition
          ]
        | [
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition
          ]
        | [
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition
          ]
        | [
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition
          ];
    }
  | {
      /**
       * @minItems 1
       * @maxItems 20
       */
      any:
        | [Condition]
        | [Condition, Condition]
        | [Condition, Condition, Condition]
        | [Condition, Condition, Condition, Condition]
        | [Condition, Condition, Condition, Condition, Condition]
        | [Condition, Condition, Condition, Condition, Condition, Condition]
        | [Condition, Condition, Condition, Condition, Condition, Condition, Condition]
        | [Condition, Condition, Condition, Condition, Condition, Condition, Condition, Condition]
        | [Condition, Condition, Condition, Condition, Condition, Condition, Condition, Condition, Condition]
        | [Condition, Condition, Condition, Condition, Condition, Condition, Condition, Condition, Condition, Condition]
        | [
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition
          ]
        | [
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition
          ]
        | [
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition
          ]
        | [
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition
          ]
        | [
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition
          ]
        | [
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition
          ]
        | [
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition
          ]
        | [
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition
          ]
        | [
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition
          ]
        | [
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition,
            Condition
          ];
    };
/**
 * This interface was referenced by `FortitudeStrategySpec`'s JSON-Schema
 * via the `definition` "exitCondition".
 */
export type ExitCondition =
  | {
      take_profit_pct: number;
    }
  | {
      /**
       * Percent of the entry price, not of margin. At 10x a 5% stop costs half the margin.
       */
      stop_loss_pct: number;
    }
  | {
      /**
       * Stop placed this many ATRs from entry, so it widens in volatile conditions.
       */
      stop_loss_atr: number;
      atr_period?: number;
    }
  | {
      trailing_stop_pct: number;
    }
  | {
      /**
       * Hours, not days: perps run continuously and funding is charged by the hour-block, so a holding limit in days is the wrong unit.
       */
      max_holding_hours: number;
    }
  | {
      max_holding_bars: number;
    }
  | {
      /**
       * Close when funding turns expensive against the position. Unique to perps, and often the difference between a profitable carry and a slow bleed.
       */
      funding_exceeds_bps: number;
    }
  | {
      rule: Condition;
    };
/**
 * How much to open. Amounts are in the venue's margin currency, usually USDT.
 *
 * This interface was referenced by `FortitudeStrategySpec`'s JSON-Schema
 * via the `definition` "sizing".
 */
export type Sizing =
  | {
      type: "fixed_margin";
      /**
       * Margin committed per position. Notional is this times leverage.
       */
      margin: number;
    }
  | {
      type: "fixed_notional";
      notional: number;
    }
  | {
      type: "percent_of_equity";
      percent: number;
    }
  | {
      type: "risk_per_trade";
      /**
       * Size derived from the distance to the stop. The validator rejects this without a stop.
       */
      percent: number;
    };
/**
 * This interface was referenced by `FortitudeStrategySpec`'s JSON-Schema
 * via the `definition` "fees".
 */
export type Fees =
  | "venue_default"
  | {
      maker_bps: number;
      taker_bps: number;
    };
/**
 * How funding is treated in a run.
 *
 * This interface was referenced by `FortitudeStrategySpec`'s JSON-Schema
 * via the `definition` "funding".
 */
export type Funding =
  | "actual"
  | {
      /**
       * A flat rate, for what-if runs. Positive means longs pay.
       */
      fixed_rate_per_interval: number;
    }
  | "ignore";

/**
 * The structured form of a trader's perpetual-futures strategy. The assistant produces this; the read-back card renders exactly this; the backtester and the paper engine execute exactly this. The assistant never emits executable code.
 */
export interface FortitudeStrategySpec {
  /**
   * The trader's own name for the strategy.
   */
  name: string;
  /**
   * Increments on every edit. Nothing is ever overwritten.
   */
  version: number;
  /**
   * A strategy runs on one venue: fees, funding schedule, contract specs and available symbols all differ between them.
   */
  venue: "OTHER" | "DELTA" | "MOCHA";
  universe: Universe;
  timeframe: Timeframe;
  /**
   * Required, not defaulted. Perps are symmetric, so which side the strategy takes is part of describing it, and defaulting to long would be a silent assumption about real risk.
   */
  direction: "long" | "short";
  /**
   * When to open a position.
   */
  entry:
    | {
        /**
         * @minItems 1
         * @maxItems 20
         */
        all:
          | [Condition]
          | [Condition, Condition]
          | [Condition, Condition, Condition]
          | [Condition, Condition, Condition, Condition]
          | [Condition, Condition, Condition, Condition, Condition]
          | [Condition, Condition, Condition, Condition, Condition, Condition]
          | [Condition, Condition, Condition, Condition, Condition, Condition, Condition]
          | [Condition, Condition, Condition, Condition, Condition, Condition, Condition, Condition]
          | [Condition, Condition, Condition, Condition, Condition, Condition, Condition, Condition, Condition]
          | [
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition
            ]
          | [
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition
            ]
          | [
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition
            ]
          | [
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition
            ]
          | [
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition
            ]
          | [
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition
            ]
          | [
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition
            ]
          | [
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition
            ]
          | [
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition
            ]
          | [
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition
            ]
          | [
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition
            ];
      }
    | {
        /**
         * @minItems 1
         * @maxItems 20
         */
        any:
          | [Condition]
          | [Condition, Condition]
          | [Condition, Condition, Condition]
          | [Condition, Condition, Condition, Condition]
          | [Condition, Condition, Condition, Condition, Condition]
          | [Condition, Condition, Condition, Condition, Condition, Condition]
          | [Condition, Condition, Condition, Condition, Condition, Condition, Condition]
          | [Condition, Condition, Condition, Condition, Condition, Condition, Condition, Condition]
          | [Condition, Condition, Condition, Condition, Condition, Condition, Condition, Condition, Condition]
          | [
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition
            ]
          | [
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition
            ]
          | [
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition
            ]
          | [
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition
            ]
          | [
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition
            ]
          | [
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition
            ]
          | [
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition
            ]
          | [
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition
            ]
          | [
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition
            ]
          | [
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition
            ]
          | [
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition,
              Condition
            ];
      };
  exit: ExitGroup;
  position: Position;
  sizing: Sizing;
  costs: Costs;
  /**
   * Every gap the assistant filled on the trader's behalf. A spec with any unconfirmed assumption must not run - enforced by the validator, not by this schema.
   */
  assumptions?: Assumption[];
  /**
   * Free text from the trader. Never interpreted by the engine.
   */
  notes?: string;
}
/**
 * This interface was referenced by `FortitudeStrategySpec`'s JSON-Schema
 * via the `definition` "comparison".
 */
export interface Comparison {
  left: Operand;
  /**
   * A crossing compares this bar against the previous one, so it needs at least two bars of history.
   */
  op: ">" | ">=" | "<" | "<=" | "==" | "crosses_above" | "crosses_below";
  right: Operand;
}
/**
 * When to close it. Evaluated on every bar while a position is open. Liquidation is always an implicit exit and need not be listed.
 */
export interface ExitGroup {
  /**
   * Whichever triggers first closes the position. Liquidation is always implicit and closes it regardless.
   *
   * @minItems 1
   * @maxItems 20
   */
  any:
    | [ExitCondition]
    | [ExitCondition, ExitCondition]
    | [ExitCondition, ExitCondition, ExitCondition]
    | [ExitCondition, ExitCondition, ExitCondition, ExitCondition]
    | [ExitCondition, ExitCondition, ExitCondition, ExitCondition, ExitCondition]
    | [ExitCondition, ExitCondition, ExitCondition, ExitCondition, ExitCondition, ExitCondition]
    | [ExitCondition, ExitCondition, ExitCondition, ExitCondition, ExitCondition, ExitCondition, ExitCondition]
    | [
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition
      ]
    | [
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition
      ]
    | [
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition
      ]
    | [
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition
      ]
    | [
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition
      ]
    | [
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition
      ]
    | [
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition
      ]
    | [
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition
      ]
    | [
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition
      ]
    | [
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition
      ]
    | [
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition
      ]
    | [
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition
      ]
    | [
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition
      ];
}
/**
 * Leverage is the single biggest determinant of whether this strategy survives, so it is required and shown on the read-back card.
 *
 * This interface was referenced by `FortitudeStrategySpec`'s JSON-Schema
 * via the `definition` "position".
 */
export interface Position {
  /**
   * The validator also checks this against the contract's own maximum on the venue.
   */
  leverage: number;
  /**
   * Only "isolated" is modelled. Cross margin shares collateral across positions, which the engine does not simulate, so the validator rejects it rather than producing a backtest that cannot liquidate correctly.
   */
  margin_mode: "isolated" | "cross";
}
/**
 * Every real cost. On a perp, funding usually outweighs fees for anything held beyond a few hours.
 *
 * This interface was referenced by `FortitudeStrategySpec`'s JSON-Schema
 * via the `definition` "costs".
 */
export interface Costs {
  fees: Fees;
  /**
   * Basis points of adverse price movement assumed on every fill. 5 bps = 0.05%.
   */
  slippage_bps: number;
  funding: Funding;
}
/**
 * This interface was referenced by `FortitudeStrategySpec`'s JSON-Schema
 * via the `definition` "assumption".
 */
export interface Assumption {
  /**
   * Dotted path into this spec, e.g. entry.all[1].right - so the card can highlight the exact line.
   */
  field: string;
  /**
   * Plain words, as shown on the card.
   */
  text: string;
  /**
   * False until the trader accepts or changes it. No run may start while any assumption is false.
   */
  confirmed: boolean;
}
/**
 * This interface was referenced by `FortitudeStrategySpec`'s JSON-Schema
 * via the `definition` "exitGroup".
 */
export interface ExitGroup1 {
  /**
   * Whichever triggers first closes the position. Liquidation is always implicit and closes it regardless.
   *
   * @minItems 1
   * @maxItems 20
   */
  any:
    | [ExitCondition]
    | [ExitCondition, ExitCondition]
    | [ExitCondition, ExitCondition, ExitCondition]
    | [ExitCondition, ExitCondition, ExitCondition, ExitCondition]
    | [ExitCondition, ExitCondition, ExitCondition, ExitCondition, ExitCondition]
    | [ExitCondition, ExitCondition, ExitCondition, ExitCondition, ExitCondition, ExitCondition]
    | [ExitCondition, ExitCondition, ExitCondition, ExitCondition, ExitCondition, ExitCondition, ExitCondition]
    | [
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition
      ]
    | [
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition
      ]
    | [
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition
      ]
    | [
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition
      ]
    | [
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition
      ]
    | [
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition
      ]
    | [
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition
      ]
    | [
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition
      ]
    | [
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition
      ]
    | [
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition
      ]
    | [
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition
      ]
    | [
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition
      ]
    | [
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition,
        ExitCondition
      ];
}
