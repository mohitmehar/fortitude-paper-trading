/**
 * `GET /v1/admin/feedback`, from the wire to the staff list. Every wire key for
 * feedback is named here and nowhere else.
 */

import { WireError, bool, int, list, nullableText, obj, raw, text } from '../wire';

export interface FeedbackNote {
  id: string;
  userId: string;
  message: string;
  screen: string | null;
  path: string | null;
  contactOk: boolean;
  /** Only when he said we may contact him. */
  name: string | null;
  email: string | null;
  createdAt: string;
}

export interface FeedbackPage {
  items: FeedbackNote[];
  total: number;
  nextOffset: number | null;
}

export function decodeFeedbackPage(value: unknown): FeedbackPage {
  const body = obj(value, 'feedback');
  const next = body.next_offset;
  if (next !== null && next !== undefined && typeof next !== 'number') {
    throw new WireError('feedback.next_offset', 'expected an integer or null');
  }
  return {
    items: list(body.items, 'feedback.items', (row, path) => ({
      id: raw(row.id, `${path}.id`),
      userId: raw(row.user_id, `${path}.user_id`),
      // His own words, shown as he wrote them (React escapes them).
      message: raw(row.message, `${path}.message`),
      screen: nullableText(row.screen, `${path}.screen`),
      path: nullableText(row.path, `${path}.path`),
      contactOk: bool(row.contact_ok, `${path}.contact_ok`),
      name: nullableText(row.name, `${path}.name`),
      email:
        row.email === null || row.email === undefined ? null : text(row.email, `${path}.email`),
      createdAt: raw(row.created_at, `${path}.created_at`),
    })),
    total: int(body.total, 'feedback.total'),
    nextOffset: next === null || next === undefined ? null : int(next, 'feedback.next_offset'),
  };
}
