'use client';

import { useState } from 'react';

import { MoneyText, Nudge, type NudgeAction } from '@fortitude/ui';

import { fewerNudges, sendNudgeChoice } from '../lib/api/browser';
import { countdown } from '../lib/chart/countdown';
import { useNow } from '../lib/use-now';
import type { NudgeCostPart, NudgeWire } from '../lib/contracts';

/**
 * The nudges on a card or a chart (T12).
 *
 * Soft by construction: "Go ahead" dismisses and says so, "Wait 30 minutes" holds the card
 * and says when it comes back, "Cancel" drops it. None of the three touches the
 * risk engine, and the slide beside them stays live.
 *
 * With a saved card (`cardId`, on the trade card) his choice is sent to the
 * server, which enforces the wait: the order route refuses that card with one
 * sentence until the hold ends, and the card shows it. Without one (the
 * ticket's and the chart's previews, which are rebuilt on every change) the
 * choice stays on this page.
 *
 * Every rupee inside a cost line arrives as integer paise and is rendered by
 * `<MoneyText/>`, which is why a cost line is parts rather than a sentence.
 */

/** Fields the real nudge engine adds (PR #30); optional so either shape renders. */
type Wire = Omit<NudgeWire, 'cost'> & {
  cost?: NudgeCostPart[] | null;
  reasons?: string[];
  fewer?: boolean;
};

function cost(parts: NudgeCostPart[] | null | undefined) {
  if (parts === undefined || parts === null || parts.length === 0) return undefined;
  return (
    <>
      {parts.map((part, index) =>
        'paise' in part ? (
          <MoneyText key={index} paise={part.paise} whole />
        ) : (
          <span key={index}>{part.text}</span>
        ),
      )}
    </>
  );
}

type Held = { message: string; until: string | null };

export function NudgeList({
  nudges,
  onCancel,
  cardId,
}: {
  nudges: Wire[];
  onCancel?: () => void;
  /** The saved card these nudges are about, when there is one. */
  cardId?: string;
}) {
  const [dismissed, setDismissed] = useState<ReadonlySet<string>>(new Set());
  const [held, setHeld] = useState<Held | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  // "Go ahead" is a reminder he has read, saved with the card; the list says so
  // rather than letting the note vanish as if nothing had happened.
  const [wentAhead, setWentAhead] = useState(false);
  const now = useNow();

  const dismiss = (pattern: string) => setDismissed((prev) => new Set(prev).add(pattern));

  const act = (pattern: string) => (action: NudgeAction) => {
    setFailed(null);
    if (cardId === undefined) {
      if (action === 'wait_30') {
        setHeld({
          message:
            'Held for 30 minutes. It comes back with fresh figures, and a new card if the price has moved.',
          until: null,
        });
      } else if (action === 'cancel') {
        onCancel?.();
      } else {
        dismiss(pattern);
      }
      return;
    }
    sendNudgeChoice({ cardId, pattern, action })
      .then((result) => {
        if (action === 'wait_30') {
          setHeld({
            message: result.message ?? 'Held. This card cannot be placed until the wait ends.',
            until: result.held_until ?? null,
          });
        } else if (action === 'cancel') {
          onCancel?.();
        } else {
          dismiss(pattern);
          setWentAhead(true);
        }
      })
      .catch(() => setFailed('Your choice could not be saved just now. Try again.'));
  };

  if (held !== null) {
    const left = countdown(held.until ?? undefined, now);
    return (
      <p role="status" className="text-amber text-[13px]">
        {held.message}
        {left === null ? null : <span className="num"> Comes back {left}.</span>}
      </p>
    );
  }

  return (
    <>
      {nudges
        .filter((n) => !dismissed.has(n.pattern))
        .map((n) => (
          <Nudge
            key={n.pattern}
            text={n.text}
            reasons={n.reasons}
            costLine={cost(n.cost)}
            source={n.source}
            onAction={act(n.pattern)}
            onFewer={() => {
              dismiss(n.pattern);
              void fewerNudges(n.pattern).catch(() => undefined);
            }}
          />
        ))}
      {wentAhead && nudges.every((n) => dismissed.has(n.pattern)) ? (
        <p role="status" data-testid="nudge-acknowledged" className="text-fg-3 text-[13px]">
          Noted: you chose to go ahead. This is a reminder only, and it is saved with this card.
        </p>
      ) : null}
      {failed === null ? null : (
        <p role="alert" className="text-down text-[13px]">
          {failed}
        </p>
      )}
    </>
  );
}
