'use client';

import { useState } from 'react';

/**
 * The clarity signal (Z3): one tap, 1 to 5, on "Did you understand what would
 * happen?", asked after a trade is confirmed or a strategy is switched on.
 *
 * It is one of the bake-off's six signals and nothing else produced it, so it
 * has to be asked somewhere. At most once per mode per day, which the server
 * enforces: `POST /v1/clarity {mode, score}` is idempotent per mode per day,
 * and this control does not try to remember.
 *
 * The question and the thanks are the api's own fixed wording
 * (`fortitude_api.copy.CLARITY_QUESTION`, `CLARITY_THANKS`).
 */

const SCORES = [1, 2, 3, 4, 5] as const;

export function ClarityPrompt({
  mode,
}: {
  mode: 'manual' | 'chart' | 'rules' | 'agent' | 'strategy';
}) {
  const [answered, setAnswered] = useState(false);

  if (answered) {
    return (
      <p role="status" className="text-fg-2 text-[13px]">
        Thanks.
      </p>
    );
  }

  return (
    <fieldset className="rounded-section border-line bg-high border px-3.5 py-3">
      <legend className="text-fg-2 px-1 text-[13px]">Did you understand what would happen?</legend>
      <div className="mt-1 flex flex-wrap items-center gap-2">
        <span className="text-fg-3 text-xs">Not at all</span>
        {SCORES.map((score) => (
          <button
            key={score}
            type="button"
            onClick={() => setAnswered(true)}
            aria-label={`${score} out of 5, for ${mode}`}
            className="rounded-control border-line-faint text-fg hover:bg-hover num min-h-11 min-w-11 border text-sm"
          >
            {score}
          </button>
        ))}
        <span className="text-fg-3 text-xs">Completely</span>
      </div>
    </fieldset>
  );
}
