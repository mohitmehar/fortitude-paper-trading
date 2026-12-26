/**
 * `POST /v1/kisa/intent`, from the api's JSON to `ChatIntent`.
 *
 * Mirrors `chat_intent.v1` plus the fields code adds. Strict: an answer that
 * does not decode throws, and the chat then treats the message as a question.
 */

import { INSTRUMENTS } from '../../instruments';
import { CHAT_FIELDS, CHAT_KINDS, type ChatField, type ChatIntent } from '../../wire/chat';
import { arrOr, bool, nullableText, obj, oneOf, text } from '../wire';

const DIGITS = /^\d{1,7}$/;
const PRICE = /^\d{1,9}(?:\.\d{1,2})?$/;
const SIDES = ['buy', 'sell'] as const;

function fields(value: unknown, path: string): ChatField[] {
  return arrOr(value, path).map((f, i) => oneOf(f, `${path}[${i}]`, CHAT_FIELDS));
}

function matching(value: unknown, path: string, pattern: RegExp): string | null {
  const v = nullableText(value, path);
  if (v !== null && !pattern.test(v)) throw new Error(`${path}: not a plain number`);
  return v;
}

export function decodeChatIntent(value: unknown): ChatIntent {
  const o = obj(value, 'intent');
  const instrument = nullableText(o.instrument, 'intent.instrument');
  if (instrument !== null && !INSTRUMENTS.some((i) => i.id === instrument)) {
    throw new Error('intent.instrument: not one of ours');
  }
  return {
    kind: oneOf(o.kind, 'intent.kind', CHAT_KINDS),
    instrument,
    side: o.side === null || o.side === undefined ? null : oneOf(o.side, 'intent.side', SIDES),
    rupeesAtRisk: matching(o.rupees_at_risk, 'intent.rupees_at_risk', DIGITS),
    limitPriceRupees: matching(o.limit_price_rupees, 'intent.limit_price_rupees', PRICE),
    amber: fields(o.amber, 'intent.amber'),
    fromScreen: fields(o.from_screen, 'intent.from_screen'),
    missing: fields(o.missing, 'intent.missing'),
    ruleText: nullableText(o.rule_text, 'intent.rule_text'),
    say: o.say === undefined ? '' : text(o.say, 'intent.say'),
    fallback: bool(o.fallback, 'intent.fallback'),
  };
}
