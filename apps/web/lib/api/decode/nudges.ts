/**
 * `POST /v1/nudges` and the two nudge writes, decoded without trust (T12).
 *
 * A nudge is shown only when every part of it is the shape the api sends: a
 * known pattern, one sentence, plain reasons, and a cost line whose rupee parts
 * are integer paise. Anything else decodes to `null` and the screen shows no
 * nudge rather than half of one. A nudge is soft, so showing none is the safe
 * failure; it never blocks the slide.
 */

import type { NudgeCostPart, NudgePattern, NudgeWire } from '../../contracts';

type Rec = Record<string, unknown>;

const PATTERNS: readonly NudgePattern[] = [
  'revenge_trade',
  'sizing_up_after_a_loss',
  'widening_the_stop',
  'averaging_down',
  'overtrading',
  'chasing_a_move',
  'trading_into_an_event',
  'late_night',
];

const ACTIONS = ['go_ahead', 'wait_30', 'cancel'] as const;
export type NudgeActionName = (typeof ACTIONS)[number];

function rec(value: unknown): Rec | null {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Rec)
    : null;
}

function text(value: unknown): value is string {
  return typeof value === 'string' && value !== '';
}

function pattern(value: unknown): NudgePattern | null {
  return PATTERNS.find((p) => p === value) ?? null;
}

function costPart(value: unknown): NudgeCostPart | null {
  const r = rec(value);
  if (r === null) return null;
  if (typeof r.paise === 'string' && /^-?\d+$/.test(r.paise)) return { paise: r.paise };
  if (typeof r.text === 'string') return { text: r.text };
  return null;
}

function nudge(value: unknown): NudgeWire | null {
  const r = rec(value);
  if (r === null) return null;
  const p = pattern(r.pattern);
  if (p === null || !text(r.text)) return null;
  if (r.source !== 'fixed' && r.source !== 'ai') return null;
  if (!Array.isArray(r.reasons) || !r.reasons.every(text)) return null;
  let cost: NudgeCostPart[] | undefined;
  if (r.cost !== null && r.cost !== undefined) {
    if (!Array.isArray(r.cost)) return null;
    const parts = r.cost.map(costPart);
    if (parts.some((part) => part === null)) return null;
    cost = parts as NudgeCostPart[];
  }
  const actions = Array.isArray(r.actions)
    ? r.actions.filter((a): a is NudgeActionName => ACTIONS.some((known) => known === a))
    : [...ACTIONS];
  return {
    pattern: p,
    text: r.text,
    cost,
    source: r.source,
    reasons: r.reasons as string[],
    fewer: r.fewer === true,
    actions,
  };
}

/** The whole answer, or null if any nudge in it is not well formed. */
export function decodeNudges(body: unknown): NudgeWire[] | null {
  const r = rec(body);
  if (r === null || !Array.isArray(r.nudges)) return null;
  const out = r.nudges.map(nudge);
  return out.some((n) => n === null) ? null : (out as NudgeWire[]);
}

export interface NudgeChoiceDone {
  action: NudgeActionName;
  /** ISO time the card is held until, for "wait_30". */
  heldUntil: string | null;
  message: string;
}

/** `POST /v1/nudges/choice`. */
export function decodeNudgeChoice(body: unknown): NudgeChoiceDone | null {
  const r = rec(body);
  if (r === null || !text(r.message)) return null;
  const action = ACTIONS.find((a) => a === r.action);
  if (action === undefined) return null;
  if (r.held_until !== null && !text(r.held_until)) return null;
  if (action === 'wait_30' && r.held_until === null) return null;
  return { action, heldUntil: r.held_until, message: r.message };
}

/** `PUT /v1/nudges/preferences/{pattern}`. */
export function decodeNudgeFewer(
  body: unknown,
  want: NudgePattern,
): { fewer: boolean; message: string } | null {
  const r = rec(body);
  if (r === null || r.pattern !== want || typeof r.fewer !== 'boolean' || !text(r.message)) {
    return null;
  }
  return { fewer: r.fewer, message: r.message };
}
