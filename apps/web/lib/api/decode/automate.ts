/**
 * The Automate hub's reading of `GET /v1/agent/mandate`: only whether the
 * agent is on, for what, until when, and the api's own next-event sentence.
 *
 * Narrow on purpose. The agent screen (its own track) owns the full mandate
 * form; the hub needs four fields, and decoding just those keeps the two from
 * stepping on each other while both are being built.
 */

import { arrOr, obj, optText, text } from '../wire';

export interface AgentStatus {
  /** `mandate.status`, e.g. "active"; null when he has never signed one. */
  status: string | null;
  version: number | null;
  /** ISO timestamp, or null. */
  expiresAt: string | null;
  /** Lower-case instrument ids the mandate covers, e.g. ["gold", "oil"]. */
  instruments: string[];
  /** `copy.AGENT_NEXT_EVENT` or `copy.AGENT_NO_EVENT`, as sent. */
  nextEventNote?: string;
  /** "Every trade it proposes comes to you to confirm." (`copy.AGENT_CONFIRM_ONLY`) */
  approvalNote?: string;
  /** Set while STOP or the kill switch holds new switch-ons. */
  blockReason?: string;
  /** `[{id, name}]`: so an instrument id can be shown as its plain name. */
  instrumentNames: Record<string, string>;
}

export function decodeAgentStatus(value: unknown): AgentStatus {
  const body = obj(value, 'mandate');
  const names: Record<string, string> = {};
  for (const [i, item] of arrOr(body.instruments, 'mandate.instruments').entries()) {
    const row = obj(item, `mandate.instruments[${i}]`);
    names[text(row.id, `mandate.instruments[${i}].id`)] = text(
      row.name,
      `mandate.instruments[${i}].name`,
    );
  }
  const current =
    body.current === undefined || body.current === null ? null : obj(body.current, 'current');
  return {
    status: current === null ? null : text(current.status, 'current.status'),
    version:
      current === null || typeof current.version !== 'number' ? null : Number(current.version),
    expiresAt:
      current === null ? null : (optText(current.expires_at, 'current.expires_at') ?? null),
    instruments:
      current === null
        ? []
        : arrOr(current.instruments, 'current.instruments').map((x, i) =>
            text(x, `current.instruments[${i}]`),
          ),
    nextEventNote: optText(body.next_event_note, 'mandate.next_event_note'),
    approvalNote: optText(body.approval_note, 'mandate.approval_note'),
    blockReason: optText(body.block_reason, 'mandate.block_reason'),
    instrumentNames: names,
  };
}

/** Signed and not yet past its expiry. The api keeps an expired row as 'signed' until a sweep. */
export function agentIsOn(agent: AgentStatus, now: Date): boolean {
  if (agent.status !== 'signed') return false;
  if (agent.expiresAt === null) return true;
  const ends = new Date(agent.expiresAt).getTime();
  return Number.isNaN(ends) || ends > now.getTime();
}
