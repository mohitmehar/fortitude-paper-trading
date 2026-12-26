/**
 * Ask Kisa, as the screens see it: `kisa_answer.v1` with camelCase keys.
 *
 * Every sentence was assembled by the api. A figure in a sentence is a
 * code-computed fact's own value, and `facts` lists the ones cited so the
 * screen can show where each came from. Kisa reads only: nothing here places,
 * changes or closes anything.
 */

export type KisaStatus = 'answered' | 'declined' | 'abstained';

export type KisaReason =
  | ''
  | 'tip_request'
  | 'action_request'
  | 'empty'
  | 'too_long'
  | 'cost_cap'
  | 'model_unavailable'
  | 'invalid_reply'
  | 'no_facts';

export interface KisaSentence {
  text: string;
  facts: string[];
}

export interface KisaFact {
  id: string;
  tool: string;
  label: string;
  value: string;
  href: string | null;
}

export interface KisaLink {
  href: string;
  label: string;
}

export interface KisaAnswer {
  status: KisaStatus;
  reason: KisaReason;
  sentences: KisaSentence[];
  facts: KisaFact[];
  links: KisaLink[];
  toolsUsed: string[];
  note: string;
  askedAt: string;
}
