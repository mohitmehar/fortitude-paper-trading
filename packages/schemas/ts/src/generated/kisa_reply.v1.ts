/* Generated from packages/schemas/json/kisa_reply.v1.json by `make gen-schemas`. Do not edit. */

/**
 * What the model may return when it answers a question to Kisa: a verdict, up to four short sentences that cite code-computed facts by id, and up to three links from a fixed list. Every figure in an answer is a {fN} placeholder that code replaces with the fact's own value; the model writes no digit, no number word, no link of its own and no instruction to trade. A reply that fails this schema, or the code checks after it, is not shown (rule 4).
 */
export interface KisaModelReply {
  /**
   * decline_advice: he asked for a tip, a direction or a prediction. decline_action: he asked Kisa to place, change or close something. cannot_answer: the facts do not answer it.
   */
  verdict: "answer" | "decline_advice" | "decline_action" | "cannot_answer";
  /**
   * @maxItems 4
   */
  sentences:
    | []
    | [
        {
          /**
           * Plain words. Figures only as {fN} placeholders naming a fact id.
           */
          text: string;
          /**
           * @maxItems 6
           */
          facts:
            | []
            | [string]
            | [string, string]
            | [string, string, string]
            | [string, string, string, string]
            | [string, string, string, string, string]
            | [string, string, string, string, string, string];
        }
      ]
    | [
        {
          /**
           * Plain words. Figures only as {fN} placeholders naming a fact id.
           */
          text: string;
          /**
           * @maxItems 6
           */
          facts:
            | []
            | [string]
            | [string, string]
            | [string, string, string]
            | [string, string, string, string]
            | [string, string, string, string, string]
            | [string, string, string, string, string, string];
        },
        {
          /**
           * Plain words. Figures only as {fN} placeholders naming a fact id.
           */
          text: string;
          /**
           * @maxItems 6
           */
          facts:
            | []
            | [string]
            | [string, string]
            | [string, string, string]
            | [string, string, string, string]
            | [string, string, string, string, string]
            | [string, string, string, string, string, string];
        }
      ]
    | [
        {
          /**
           * Plain words. Figures only as {fN} placeholders naming a fact id.
           */
          text: string;
          /**
           * @maxItems 6
           */
          facts:
            | []
            | [string]
            | [string, string]
            | [string, string, string]
            | [string, string, string, string]
            | [string, string, string, string, string]
            | [string, string, string, string, string, string];
        },
        {
          /**
           * Plain words. Figures only as {fN} placeholders naming a fact id.
           */
          text: string;
          /**
           * @maxItems 6
           */
          facts:
            | []
            | [string]
            | [string, string]
            | [string, string, string]
            | [string, string, string, string]
            | [string, string, string, string, string]
            | [string, string, string, string, string, string];
        },
        {
          /**
           * Plain words. Figures only as {fN} placeholders naming a fact id.
           */
          text: string;
          /**
           * @maxItems 6
           */
          facts:
            | []
            | [string]
            | [string, string]
            | [string, string, string]
            | [string, string, string, string]
            | [string, string, string, string, string]
            | [string, string, string, string, string, string];
        }
      ]
    | [
        {
          /**
           * Plain words. Figures only as {fN} placeholders naming a fact id.
           */
          text: string;
          /**
           * @maxItems 6
           */
          facts:
            | []
            | [string]
            | [string, string]
            | [string, string, string]
            | [string, string, string, string]
            | [string, string, string, string, string]
            | [string, string, string, string, string, string];
        },
        {
          /**
           * Plain words. Figures only as {fN} placeholders naming a fact id.
           */
          text: string;
          /**
           * @maxItems 6
           */
          facts:
            | []
            | [string]
            | [string, string]
            | [string, string, string]
            | [string, string, string, string]
            | [string, string, string, string, string]
            | [string, string, string, string, string, string];
        },
        {
          /**
           * Plain words. Figures only as {fN} placeholders naming a fact id.
           */
          text: string;
          /**
           * @maxItems 6
           */
          facts:
            | []
            | [string]
            | [string, string]
            | [string, string, string]
            | [string, string, string, string]
            | [string, string, string, string, string]
            | [string, string, string, string, string, string];
        },
        {
          /**
           * Plain words. Figures only as {fN} placeholders naming a fact id.
           */
          text: string;
          /**
           * @maxItems 6
           */
          facts:
            | []
            | [string]
            | [string, string]
            | [string, string, string]
            | [string, string, string, string]
            | [string, string, string, string, string]
            | [string, string, string, string, string, string];
        }
      ];
  /**
   * @maxItems 3
   */
  links:
    | []
    | [
        | "/home"
        | "/positions"
        | "/limits"
        | "/rules"
        | "/news"
        | "/trade/ticket"
        | "/trade/card"
        | "/strategies"
        | "/activity"
        | "/agent"
        | "/automate"
        | "/settings"
        | "/stop"
        | "/feedback"
      ]
    | [
        (
          | "/home"
          | "/positions"
          | "/limits"
          | "/rules"
          | "/news"
          | "/trade/ticket"
          | "/trade/card"
          | "/strategies"
          | "/activity"
          | "/agent"
          | "/automate"
          | "/settings"
          | "/stop"
          | "/feedback"
        ),
        (
          | "/home"
          | "/positions"
          | "/limits"
          | "/rules"
          | "/news"
          | "/trade/ticket"
          | "/trade/card"
          | "/strategies"
          | "/activity"
          | "/agent"
          | "/automate"
          | "/settings"
          | "/stop"
          | "/feedback"
        )
      ]
    | [
        (
          | "/home"
          | "/positions"
          | "/limits"
          | "/rules"
          | "/news"
          | "/trade/ticket"
          | "/trade/card"
          | "/strategies"
          | "/activity"
          | "/agent"
          | "/automate"
          | "/settings"
          | "/stop"
          | "/feedback"
        ),
        (
          | "/home"
          | "/positions"
          | "/limits"
          | "/rules"
          | "/news"
          | "/trade/ticket"
          | "/trade/card"
          | "/strategies"
          | "/activity"
          | "/agent"
          | "/automate"
          | "/settings"
          | "/stop"
          | "/feedback"
        ),
        (
          | "/home"
          | "/positions"
          | "/limits"
          | "/rules"
          | "/news"
          | "/trade/ticket"
          | "/trade/card"
          | "/strategies"
          | "/activity"
          | "/agent"
          | "/automate"
          | "/settings"
          | "/stop"
          | "/feedback"
        )
      ];
}
