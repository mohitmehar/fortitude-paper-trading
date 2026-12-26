/* Generated from packages/schemas/json/kisa_answer.v1.json by `make gen-schemas`. Do not edit. */

/**
 * What POST /v1/kisa/ask returns. Every sentence was assembled by code: fixed wording for a decline or an abstention, or the model's plain words with each figure substituted from a code-computed fact. Every figure in a sentence appears in one of the cited facts. Kisa reads only: nothing here places, changes or closes anything.
 */
export interface KisaAnswer {
  status: "answered" | "declined" | "abstained";
  /**
   * Why it was declined or abstained; empty when answered.
   */
  reason:
    | ""
    | "tip_request"
    | "action_request"
    | "empty"
    | "too_long"
    | "cost_cap"
    | "model_unavailable"
    | "invalid_reply"
    | "no_facts";
  /**
   * @maxItems 4
   */
  sentences:
    | []
    | [
        {
          text: string;
          facts: string[];
        }
      ]
    | [
        {
          text: string;
          facts: string[];
        },
        {
          text: string;
          facts: string[];
        }
      ]
    | [
        {
          text: string;
          facts: string[];
        },
        {
          text: string;
          facts: string[];
        },
        {
          text: string;
          facts: string[];
        }
      ]
    | [
        {
          text: string;
          facts: string[];
        },
        {
          text: string;
          facts: string[];
        },
        {
          text: string;
          facts: string[];
        },
        {
          text: string;
          facts: string[];
        }
      ];
  /**
   * The code-computed facts the sentences cite, so a screen can show where each figure came from.
   */
  facts: {
    id: string;
    tool: string;
    label: string;
    value: string;
    href?: string | null;
  }[];
  /**
   * @maxItems 4
   */
  links:
    | []
    | [
        {
          href: string;
          label: string;
        }
      ]
    | [
        {
          href: string;
          label: string;
        },
        {
          href: string;
          label: string;
        }
      ]
    | [
        {
          href: string;
          label: string;
        },
        {
          href: string;
          label: string;
        },
        {
          href: string;
          label: string;
        }
      ]
    | [
        {
          href: string;
          label: string;
        },
        {
          href: string;
          label: string;
        },
        {
          href: string;
          label: string;
        },
        {
          href: string;
          label: string;
        }
      ];
  tools_used: string[];
  note: string;
  asked_at: string;
}
