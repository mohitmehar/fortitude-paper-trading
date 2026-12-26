/**
 * `POST /v1/kisa/ask`, from the api's JSON to `KisaAnswer`.
 *
 * Mirrors `packages/schemas/json/kisa_answer.v1.json`. A link that is not an
 * in-app path is dropped here as well as on the server: Kisa never sends him
 * anywhere outside the app.
 */

import type { KisaAnswer, KisaFact, KisaLink, KisaSentence } from '../../wire/kisa';
import { arrOr, list, nullableText, obj, oneOf, raw, text, type WireObject } from '../wire';

const STATUS = ['answered', 'declined', 'abstained'] as const;
const REASON = [
  '',
  'tip_request',
  'action_request',
  'empty',
  'too_long',
  'cost_cap',
  'model_unavailable',
  'invalid_reply',
  'no_facts',
] as const;

const IN_APP = /^\/[A-Za-z0-9/_-]*$/;

function sentence(s: WireObject, path: string): KisaSentence {
  return {
    text: text(s.text, `${path}.text`),
    facts: arrOr(s.facts, `${path}.facts`).map((f, i) => raw(f, `${path}.facts[${i}]`)),
  };
}

function fact(f: WireObject, path: string): KisaFact {
  return {
    id: raw(f.id, `${path}.id`),
    tool: raw(f.tool, `${path}.tool`),
    label: text(f.label, `${path}.label`),
    value: text(f.value, `${path}.value`),
    href: nullableText(f.href, `${path}.href`),
  };
}

function link(l: WireObject, path: string): KisaLink {
  return { href: raw(l.href, `${path}.href`), label: text(l.label, `${path}.label`) };
}

export function decodeKisaAnswer(value: unknown): KisaAnswer {
  const o = obj(value, 'kisa');
  return {
    status: oneOf(o.status, 'kisa.status', STATUS),
    reason: oneOf(o.reason, 'kisa.reason', REASON),
    sentences: list(o.sentences, 'kisa.sentences', sentence),
    facts: list(o.facts, 'kisa.facts', fact).map((f) =>
      f.href !== null && !IN_APP.test(f.href) ? { ...f, href: null } : f,
    ),
    links: list(o.links, 'kisa.links', link).filter((l) => IN_APP.test(l.href)),
    toolsUsed: arrOr(o.tools_used, 'kisa.tools_used').map((t, i) =>
      raw(t, `kisa.tools_used[${i}]`),
    ),
    note: text(o.note, 'kisa.note'),
    askedAt: raw(o.asked_at, 'kisa.asked_at'),
  };
}
